#include "loader.h"
#include <fstream>
#include <iostream>
#include <cmath>
#include <vector>
#include <stdexcept>
#include <nlohmann/json.hpp>
#include "mobility.h"
#include "data_validation.h"
#include "taxi.h"
#include <unordered_set>
#include <algorithm>
#include <cstdint>
#include <iomanip>
#include <sstream>

using json = nlohmann::json;

static std::string snapshotFingerprint(const std::string& content) {
    std::uint64_t hash = 14695981039346656037ULL;
    for (const unsigned char byte : content) {
        hash ^= byte;
        hash *= 1099511628211ULL;
    }
    std::ostringstream output;
    output << std::hex << std::setfill('0') << std::setw(16) << hash;
    return output.str();
}

// 두 정류소 간 직선거리 (km) — Haversine
static double calcDistance(double lat1, double lng1, double lat2, double lng2) {
    const double R = 6371.0;
    const double PI = 3.14159265358979323846;
    double dLat = (lat2 - lat1) * PI / 180.0;
    double dLng = (lng2 - lng1) * PI / 180.0;
    double a = std::sin(dLat/2)*std::sin(dLat/2)
             + std::cos(lat1*PI/180.0)*std::cos(lat2*PI/180.0)
             * std::sin(dLng/2)*std::sin(dLng/2);
    a = std::clamp(a, 0.0, 1.0);
    return R * 2 * std::atan2(std::sqrt(a), std::sqrt(1-a));
}

// 거리 기반 버스 시간 추정 (분)
// 심야버스 평균 속도 약 30km/h = 0.5km/min
static int estimateTime(double distKm) {
    return std::max(3, (int)(distKm / 0.5));
}

int loadNightBus(TransportGraph& graph, const std::string& jsonPath) {
    std::ifstream f(jsonPath);
    if (!f.is_open()) {
        std::cerr << "[로더] 파일 열기 실패: " << jsonPath << "\n";
        throw std::runtime_error("Cannot open night bus data: " + jsonPath);
    }

    std::ostringstream rawBuffer;
    rawBuffer << f.rdbuf();
    if (!f.eof() && f.fail()) throw std::runtime_error("Cannot read night bus data: " + jsonPath);
    const std::string raw = rawBuffer.str();
    json data = json::parse(raw);
    const int fare = nightway::data::count(data.at("fare"), "fare");
    const auto& routes = nightway::data::array(data.at("routes"), "routes");
    // Commit only after every route validates: late errors leave the graph unchanged.
    TransportGraph staged = graph;
    std::unordered_set<std::string> routeIds;

    int totalNodes = 0;
    int totalEdges = 0;
    int totalStopOccurrences = 0;

    for (const auto& route : routes) {
        const std::string routeId = nightway::data::text(route.at("id"), "route.id");
        if (!routeIds.insert(routeId).second) throw std::invalid_argument("Duplicate bus route id: " + routeId);
        const auto& stops = nightway::data::array(route.at("stops"), "route.stops");
        totalStopOccurrences += static_cast<int>(stops.size());

        for (auto& stop : stops) {
            const auto id = nightway::data::text(stop.at("id"), "stop.id");
            const auto name = nightway::data::text(stop.at("name"), "stop.name");
            const double lat = nightway::data::coordinate(stop.at("lat"), 90, "stop.lat");
            const double lng = nightway::data::coordinate(stop.at("lng"), 180, "stop.lng");

            const auto existing = staged.getNode(id);
            if (existing && (existing->bikeStation || existing->name != name
                || std::abs(existing->lat-lat) > 1e-9 || std::abs(existing->lng-lng) > 1e-9))
                throw std::invalid_argument("Conflicting bus stop id: " + id);
            if (!existing) {
                staged.addNode(id, name, lat, lng);
                totalNodes++;
            }
        }

        for (size_t i = 0; i + 1 < stops.size(); ++i) {
            std::string fromId = stops[i]["id"].get<std::string>();
            std::string toId   = stops[i+1]["id"].get<std::string>();

            double lat1 = stops[i]["lat"].get<double>();
            double lng1 = stops[i]["lng"].get<double>();
            double lat2 = stops[i+1]["lat"].get<double>();
            double lng2 = stops[i+1]["lng"].get<double>();

            double dist = calcDistance(lat1, lng1, lat2, lng2);
            int time    = estimateTime(dist);

            staged.addEdge(fromId, toId, Mode::BUS, fare, time, dist, routeId);
            totalEdges++;
        }
    }

    TransportGraph::BusDataInfo busInfo;
    if (data.contains("sourceDate"))
        busInfo.sourceDate = nightway::data::text(data.at("sourceDate"), "sourceDate");
    busInfo.sourceFile = jsonPath;
    busInfo.snapshotFingerprint = snapshotFingerprint(raw);
    busInfo.loadedRoutes = static_cast<int>(routes.size());
    busInfo.loadedStopOccurrences = totalStopOccurrences;
    staged.setBusDataInfo(busInfo);
    graph = std::move(staged);
    std::cout << "[로더] nightbus.json 로드 완료"
              << " | 노드 +" << totalNodes
              << " | 엣지 +" << totalEdges << "\n";
    return fare;
}

// =====================
// 따릉이 정류소 로더
// =====================

// 따릉이 속도 약 15km/h = 0.25km/min
static int estimateBikeTime(double distKm) {
    return std::max(2, static_cast<int>(std::ceil(distKm / 0.25)));
}

struct BikeStation {
    std::string id;
    std::string name;
    double lat;
    double lng;
    int available;
    bool returnAllowed;
    bool returnKnown;
};

void loadBikeStations(TransportGraph& graph,
                      const std::string& jsonPath,
                      const std::vector<std::string>& baseNodeIds,
                      double radiusKm, double rideRadiusKm) {
    if (!std::isfinite(radiusKm) || radiusKm < 0
        || !std::isfinite(rideRadiusKm) || rideRadiusKm < 0)
        throw std::invalid_argument("Invalid bike connection radius");
    std::ifstream f(jsonPath);
    if (!f.is_open()) {
        std::cerr << "[로더] 파일 열기 실패: " << jsonPath << "\n";
        throw std::runtime_error("Cannot open bike data: " + jsonPath);
    }

    std::vector<Node> bases;
    std::unordered_set<std::string> baseIds;
    if (baseNodeIds.empty()) throw std::invalid_argument("Bike base nodes must not be empty");
    for (const auto& id : baseNodeIds) {
        if (!baseIds.insert(id).second) throw std::invalid_argument("Duplicate bike base node: " + id);
        const Node* base = graph.getNode(id);
        if (!base) throw std::invalid_argument("Missing bike base node: " + id);
        bases.push_back(*base);
    }

    json data = json::parse(f);

    TransportGraph::BikeDataInfo info;
    if (data.contains("fetchedAt") && !data.at("fetchedAt").is_null())
        info.fetchedAt = nightway::data::text(data.at("fetchedAt"), "fetchedAt");
    if (data.contains("source") && !data.at("source").is_null())
        info.source = nightway::data::text(data.at("source"), "source");
    // Empty stations remain return destinations. racks is not a return-space
    // observation; absent returnAvailable is explicitly unknown.
    std::vector<BikeStation> nearby;
    const auto& stations = nightway::data::array(data.at("stations"), "stations");
    if (data.contains("total") && nightway::data::count(data.at("total"), "total") != static_cast<int>(stations.size()))
        throw std::invalid_argument("Bike station total does not match array size");
    std::unordered_set<std::string> stationIds;
    for (const auto& s : stations) {
        const auto id = nightway::data::text(s.at("id"), "station.id");
        const auto name = nightway::data::text(s.at("name"), "station.name");
        if (!stationIds.insert(id).second || graph.getNode(id))
            throw std::invalid_argument("Duplicate bike station id: " + id);
        const int available = nightway::data::count(s.at("available"), "station.available");
        if (s.contains("racks")) nightway::data::count(s.at("racks"), "station.racks");
        const double lat = nightway::data::coordinate(s.at("lat"), 90, "station.lat");
        const double lng = nightway::data::coordinate(s.at("lng"), 180, "station.lng");
        const bool returnKnown = s.contains("returnAvailable") && !s.at("returnAvailable").is_null();
        if (returnKnown && !s.at("returnAvailable").is_boolean())
            throw std::invalid_argument("returnAvailable must be bool or null");
        const bool returnAllowed = returnKnown ? s.at("returnAvailable").get<bool>() : true;
        const bool selected = std::any_of(bases.begin(), bases.end(), [&](const Node& base) {
            return calcDistance(base.lat, base.lng, lat, lng) <= radiusKm;
        });
        if (!selected) continue;
        nearby.push_back({id, name, lat, lng, available, returnAllowed, returnKnown});
        if (!returnKnown) ++info.unknownReturnStations;
    }

    TransportGraph staged = graph;
    // Separate self-loops make rental and return explicit in each path.
    for (auto& st : nearby) {
        staged.addBikeStation(st.id, st.name, st.lat, st.lng, st.available, st.returnAllowed, st.returnKnown);
        staged.addEdge(st.id, st.id, Mode::BIKE, nightway::BIKE_RENTAL_FARE,
                      nightway::BIKE_HANDLING_MINUTES, 0, "", BikeAction::RENT);
        staged.addEdge(st.id, st.id, Mode::BIKE, 0,
                      nightway::BIKE_HANDLING_MINUTES, 0, "", BikeAction::RETURN);
    }
    for (const auto& st : nearby) {
        for (const auto& base : bases) {
            const double dist = calcDistance(base.lat, base.lng, st.lat, st.lng);
            if (dist > radiusKm) continue;
            const int walkTime = std::max(1, static_cast<int>(std::ceil(dist / 0.067)));
            staged.addEdge(base.id, st.id, Mode::WALK, 0, walkTime, dist);
            staged.addEdge(st.id, base.id, Mode::WALK, 0, walkTime, dist);
        }
    }
    int rideEdges = 0;
    for (size_t i = 0; i < nearby.size(); ++i) {
        for (size_t j = i + 1; j < nearby.size(); ++j) {
            const auto& a = nearby[i]; const auto& b = nearby[j];
            const double dist = calcDistance(a.lat, a.lng, b.lat, b.lng);
            if (dist > rideRadiusKm) continue;
            const int time = estimateBikeTime(dist);
            staged.addEdge(a.id, b.id, Mode::BIKE, 0, time, dist, "", BikeAction::RIDE);
            staged.addEdge(b.id, a.id, Mode::BIKE, 0, time, dist, "", BikeAction::RIDE);
            rideEdges += 2;
        }
    }

    info.loadedStations = static_cast<int>(nearby.size());
    staged.setBikeDataInfo(info);
    graph = std::move(staged);
    std::cout << "[로더] bike_stations.json 로드 완료"
              << " | 반경 " << radiusKm << "km"
              << " | 대여/반납 대여소 +" << nearby.size()
              << " | 자전거 이동 엣지 +" << rideEdges << "\n";
}

void loadBikeStations(TransportGraph& graph, const std::string& jsonPath,
                      const std::string& baseNodeId, double radiusKm) {
    loadBikeStations(graph, jsonPath, std::vector<std::string>{baseNodeId}, radiusKm, 3.0);
}

void loadRoutedEdgeMetrics(TransportGraph& graph, const std::string& jsonPath,
                           bool strictRoadCoverage, bool addTripEdges) {
    std::ifstream f(jsonPath);
    if (!f.is_open()) throw std::runtime_error("Cannot open routing cache: " + jsonPath);
    const json data = json::parse(f);
    if (nightway::data::count(data.at("schemaVersion"), "schemaVersion") != 1)
        throw std::invalid_argument("Unsupported routing cache schemaVersion");
    const auto provider = nightway::data::text(data.at("provider"), "provider");
    const auto generatedAt = nightway::data::text(data.at("generatedAt"), "generatedAt");
    const auto& entries = nightway::data::array(data.at("edges"), "edges");

    TransportGraph staged = graph;
    TransportGraph::RoutingDataInfo info;
    info.provider = provider;
    info.generatedAt = generatedAt;
    std::unordered_set<std::string> keys;
    for (const auto& entry : entries) {
        if (!entry.is_object()) throw std::invalid_argument("routing edge must be an object");
        const auto from = nightway::data::text(entry.at("from"), "edge.from");
        const auto to = nightway::data::text(entry.at("to"), "edge.to");
        const auto modeText = nightway::data::text(entry.at("mode"), "edge.mode");
        const auto profile = nightway::data::text(entry.at("profile"), "edge.profile");
        Mode mode;
        BikeAction action = BikeAction::NONE;
        if (modeText == "walk") mode = Mode::WALK;
        else if (modeText == "bike") { mode = Mode::BIKE; action = BikeAction::RIDE; }
        else if (modeText == "taxi") mode = Mode::TAXI;
        else throw std::invalid_argument("Unsupported routing edge mode: " + modeText);
        const auto key = from + '\x1f' + to + '\x1f' + modeText;
        if (!keys.insert(key).second) throw std::invalid_argument("Duplicate routed edge: " + from + " -> " + to);

        const Node* fromNode = staged.getNode(from);
        const Node* toNode = staged.getNode(to);
        if (!fromNode || !toNode) throw std::invalid_argument("Routing cache references an unknown node");
        const double fromLat = nightway::data::coordinate(entry.at("fromLat"), 90, "edge.fromLat");
        const double fromLng = nightway::data::coordinate(entry.at("fromLng"), 180, "edge.fromLng");
        const double toLat = nightway::data::coordinate(entry.at("toLat"), 90, "edge.toLat");
        const double toLng = nightway::data::coordinate(entry.at("toLng"), 180, "edge.toLng");
        constexpr double coordinateTolerance = 1e-6;
        if (std::abs(fromNode->lat-fromLat) > coordinateTolerance
            || std::abs(fromNode->lng-fromLng) > coordinateTolerance
            || std::abs(toNode->lat-toLat) > coordinateTolerance
            || std::abs(toNode->lng-toLng) > coordinateTolerance)
            throw std::invalid_argument("Routing cache coordinates do not match graph nodes");

        const auto numeric = [](const json& value, const std::string& field) {
            if (!value.is_number()) throw std::invalid_argument(field + " must be numeric");
            const double result = value.get<double>();
            if (!std::isfinite(result) || result <= 0) throw std::invalid_argument(field + " must be positive");
            return result;
        };
        const double distanceKm = numeric(entry.at("distanceMeters"), "edge.distanceMeters") / 1000.;
        const double durationSeconds = numeric(entry.at("durationSeconds"), "edge.durationSeconds");
        const int timeMinutes = std::max(1, static_cast<int>(std::ceil(durationSeconds / 60.)));

        std::vector<GeoPoint> geometry;
        const auto& coordinates = nightway::data::array(entry.at("geometry"), "edge.geometry");
        for (const auto& point : coordinates) {
            const auto& pair = nightway::data::array(point, "edge.geometry.point");
            if (pair.size() != 2) throw std::invalid_argument("Routing geometry point must contain lng and lat");
            geometry.push_back({
                nightway::data::coordinate(pair.at(1), 90, "edge.geometry.lat"),
                nightway::data::coordinate(pair.at(0), 180, "edge.geometry.lng")
            });
        }
        if (geometry.size() < 2) throw std::invalid_argument("Routing geometry must contain at least two points");
        const int cost = mode == Mode::TAXI ? calcTaxiFare(distanceKm, isGoyangPlace(from)) : 0;
        if (addTripEdges && mode != Mode::BIKE && !staged.hasEdge(from, to, mode))
            staged.addEdge(from, to, mode, cost, timeMinutes, distanceKm);
        staged.replaceEdgeResources(from, to, mode, action, cost, timeMinutes, distanceKm,
                                    geometry, provider + ":" + profile);
        ++info.routedEdges;
        if (mode == Mode::WALK) ++info.walkEdges;
        else if (mode == Mode::BIKE) ++info.bikeEdges;
        else if (mode == Mode::TAXI) ++info.taxiEdges;
    }
    info.strictRoadCoverage = strictRoadCoverage;
    if (strictRoadCoverage) {
        info.prunedFallbackEdges = staged.removeUnroutedMovementEdges(
            info.walkEdges > 0, info.bikeEdges > 0, info.taxiEdges > 0);
    }
    staged.setRoutingDataInfo(info);
    graph = std::move(staged);
    std::cout << "[로더] routed_edges.json 적용 완료"
              << " | 제공자 " << provider << " | 실제 경로 엣지 " << info.routedEdges << "개";
    if (strictRoadCoverage)
        std::cout << " | 미검증 이동 엣지 제외 " << info.prunedFallbackEdges << "개";
    std::cout << "\n";
}
