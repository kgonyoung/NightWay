#include "route_graph.h"
#include "loader.h"
#include "search_core.h"
#include "taxi.h"
#include "data_validation.h"
#include <algorithm>
#include <cmath>
#include <iostream>
#include <cstdlib>
#include <fstream>

namespace {
void addWalkEdgeIfMissing(TransportGraph& graph, const std::string& from,
                         const std::string& to, int time, double distance) {
    if (!graph.hasEdge(from,to,Mode::WALK)) graph.addEdge(from,to,Mode::WALK,0,time,distance);
}
void addNearbyWalkEdges(TransportGraph& graph, double radiusKm) {
    const auto nodes=graph.getAllNodes();
    int added=0;
    for (std::size_t i=0; i<nodes.size(); ++i) {
        for (std::size_t j=i+1; j<nodes.size(); ++j) {
            const auto distance=nightway::geoDistance(nodes[i].lat,nodes[i].lng,nodes[j].lat,nodes[j].lng);
            if (distance>radiusKm) continue;
            const int time=std::max(1,static_cast<int>(std::round(distance/.067)));
            const bool forwardMissing=!graph.hasEdge(nodes[i].id,nodes[j].id,Mode::WALK);
            const bool backwardMissing=!graph.hasEdge(nodes[j].id,nodes[i].id,Mode::WALK);
            addWalkEdgeIfMissing(graph,nodes[i].id,nodes[j].id,time,distance);
            addWalkEdgeIfMissing(graph,nodes[j].id,nodes[i].id,time,distance);
            added+=forwardMissing+backwardMissing;
        }
    }
    std::cout << "[그래프] 자동 도보 엣지 생성 | 반경 " << radiusKm << "km | 엣지 +" << added << '\n';
}

std::vector<std::string> bikeTransferBases(const TransportGraph& graph, const Node& start,
                                           const Node& end, const std::string& roadCache) {
    std::vector<std::string> bases{start.id, end.id};
    if (roadCache.empty()) return bases;
    std::ifstream file(roadCache);
    if (!file) return bases;
    const auto data = nightway::data::json::parse(file);
    const std::string edgesField = "edges";
    const auto& edges = nightway::data::array(data.at(edgesField), edgesField);
    if (std::any_of(edges.begin(), edges.end(), [](const auto& edge) { return edge.at("mode") == "bike"; }))
        return bases;

    const auto addBase = [&](const std::string& id) {
        if (graph.getNode(id) && std::find(bases.begin(), bases.end(), id) == bases.end())
            bases.push_back(id);
    };
    for (const auto& edge : edges) {
        if (edge.at("mode") != "taxi") continue;
        if (edge.at("from") == start.id) addBase(edge.at("to").get<std::string>());
        if (edge.at("to") == end.id) addBase(edge.at("from").get<std::string>());
    }

    // Connect some stops on the remaining corridor as well as taxi transfer stops.
    // Keep the loaded bike network small for the fare/time search.
    const Node& target = bases.size() > 2 && isGoyangPlace(end.id) ? *graph.getNode(bases[2]) : end;
    if (nightway::geoDistance(start.lat, start.lng, target.lat, target.lng) < 4.0) return bases;
    const auto candidates = graph.getAllNodes();
    for (const double fraction : {0.33, 0.67}) {
        const double lat = start.lat + fraction * (target.lat - start.lat);
        const double lng = start.lng + fraction * (target.lng - start.lng);
        const Node* nearest = nullptr;
        double closest = 2.0;
        for (const auto& stop : candidates) {
            if (stop.id.rfind("SEOUL_STOP_", 0) != 0 || stop.name.find("(가상)") != std::string::npos) continue;
            const double distance = nightway::geoDistance(lat, lng, stop.lat, stop.lng);
            if (distance < closest || (nearest && distance == closest && stop.id < nearest->id)) {
                nearest = &stop;
                closest = distance;
            }
        }
        if (nearest) addBase(nearest->id);
    }
    return bases;
}
}

TransportGraph buildGraph() {
    TransportGraph graph;
    const char* configuredBusData=std::getenv("NIGHTWAY_BUS_DATA");
    const std::string busData=configuredBusData ? configuredBusData
        : "data/nightbus_official.json";
    loadNightBus(graph,busData);
    addNearbyWalkEdges(graph,.35);
    const char* configuredCache = std::getenv("NIGHTWAY_ROUTING_CACHE");
    const char* configuredStrict = std::getenv("NIGHTWAY_ROUTING_STRICT");
    const std::string strictValue = configuredStrict ? configuredStrict : "0";
    if (strictValue != "0" && strictValue != "1")
        throw std::invalid_argument("NIGHTWAY_ROUTING_STRICT must be 0 or 1");
    if (strictValue == "1" && (!configuredCache || std::string(configuredCache) == "off"))
        throw std::invalid_argument("NIGHTWAY_ROUTING_STRICT requires NIGHTWAY_ROUTING_CACHE");
    if (configuredCache && std::string(configuredCache) != "off")
        loadRoutedEdgeMetrics(graph, configuredCache, strictValue == "1");
    return graph;
}

void connectGoyangPlaces(TransportGraph& graph) {
    std::ifstream file("data/goyang_places.json");
    if (!file) throw std::runtime_error("고양 장소 자료를 읽을 수 없습니다.");
    const auto data = nightway::data::json::parse(file);
    if (nightway::data::count(data.at("schemaVersion"), "places.schemaVersion") != 1)
        throw std::invalid_argument("고양 장소 자료 형식이 올바르지 않습니다.");

    std::vector<Node> points;
    auto neighbors = graph.getAllNodes();
    for (const auto& place : nightway::data::array(data.at("places"), "places")) {
        const auto id = nightway::data::text(place.at("id"), "place.id");
        if (!isGoyangPlace(id) || graph.getNode(id))
            throw std::invalid_argument("잘못되었거나 중복된 고양 장소 ID: " + id);
        const auto name = nightway::data::text(place.at("name"), "place.name");
        const double lat = nightway::data::coordinate(place.at("lat"), 90, "place.lat");
        const double lng = nightway::data::coordinate(place.at("lng"), 180, "place.lng");
        graph.addNode(id, name, lat, lng);
        points.push_back(*graph.getNode(id));
    }
    if (graph.getRoutingDataInfo().strictRoadCoverage) return;
    for (const auto& point : points) {
        for (const auto& neighbor : neighbors) {
            const double distance = nightway::geoDistance(point.lat, point.lng, neighbor.lat, neighbor.lng);
            if (distance > .35) continue;
            const int walkTime = std::max(1, static_cast<int>(std::ceil(distance / .067)));
            addWalkEdgeIfMissing(graph, point.id, neighbor.id, walkTime, distance);
            addWalkEdgeIfMissing(graph, neighbor.id, point.id, walkTime, distance);
        }
        neighbors.push_back(point);
    }
}

void connectHome(TransportGraph& graph, double lat, double lng, int maxWalkTime) {
    if (graph.getRoutingDataInfo().strictRoadCoverage)
        throw std::invalid_argument("집까지의 도보 추정은 실제 도로 캐시 엄격 모드에서 사용할 수 없습니다.");
    if (graph.getNode(HOME_NODE_ID))
        throw std::invalid_argument("집 도착점 ID가 정류소 데이터에 이미 존재합니다.");

    const auto stops = graph.getAllNodes();
    graph.addNode(HOME_NODE_ID, "집", lat, lng);
    for (const auto& stop : stops) {
        if (stop.name.find("(가상)") != std::string::npos) continue;
        const double distance = nightway::geoDistance(stop.lat, stop.lng, lat, lng);
        const int walkTime = static_cast<int>(std::ceil(distance / .067));
        if (walkTime <= maxWalkTime)
            graph.addEdge(stop.id, HOME_NODE_ID, Mode::WALK, 0, walkTime, distance);
    }
}

std::string connectTripModes(TransportGraph& graph, const std::string& start,
                             const std::string& end, const std::string& roadCache, bool allowBike) {
    if (start == end || graph.getRoutingDataInfo().strictRoadCoverage) return "none";
    const auto& from = *graph.getNode(start);
    const auto& to = *graph.getNode(end);
    const double directKm = nightway::geoDistance(from.lat, from.lng, to.lat, to.lng);
    if (allowBike) {
        const char* bikeData = std::getenv("NIGHTWAY_BIKE_DATA");
        try {
            // One estimated ride can cover a 60-minute ticket at 15 km/h.
            const auto bases = bikeTransferBases(graph, from, to, roadCache);
            loadBikeStations(graph, bikeData ? bikeData : "data/bike_stations.json", bases, .5, 15.0);
        } catch (const std::exception& error) {
            std::cerr << "따릉이 자료 사용 불가: " << error.what() << '\n';
        }
    }
    if (directKm <= 0) return "none";
    const bool alreadyRouted = graph.hasEdge(start, end, Mode::TAXI);
    if (!alreadyRouted) {
        const double estimatedRoadKm = directKm * 1.3;
        graph.addEdge(start, end, Mode::TAXI, calcTaxiFare(estimatedRoadKm, isGoyangPlace(start)),
                      calcTaxiTime(estimatedRoadKm), estimatedRoadKm);
    }
    if (!roadCache.empty() && graph.getRoutingDataInfo().routedEdges == 0) {
        try {
            loadRoutedEdgeMetrics(graph, roadCache, false, true);
            const auto& coverage = graph.getRoutingDataInfo();
            if (coverage.bikeEdges > 0) {
                // A straight-line shortcut must not outrank the road-verified ride.
                graph.removeUnroutedMovementEdges(false, true, false);
                auto bikes = graph.getBikeDataInfo();
                bikes.extendedTickets = true;
                graph.setBikeDataInfo(bikes);
            }
            if (coverage.taxiEdges > 0) return "road";
        } catch (const std::exception& error) {
            std::cerr << "교통수단 도로 자료 사용 불가: " << error.what() << '\n';
        }
    }
    return alreadyRouted ? "road" : "estimate";
}
