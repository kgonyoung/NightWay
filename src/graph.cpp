#include "graph.h"
#include "geo.h"
#include <algorithm>
#include <cmath>
#include <stdexcept>

std::string bikeActionToString(BikeAction action) {
    switch (action) {
        case BikeAction::RENT: return "대여";
        case BikeAction::RIDE: return "이동";
        case BikeAction::RETURN: return "반납";
        default: return "";
    }
}

std::string modeToString(Mode mode) {
    switch (mode) {
        case Mode::WALK: return "도보";
        case Mode::BUS:  return "버스";
        case Mode::TAXI: return "택시";
        case Mode::BIKE: return "따릉이";
        default:         return "알 수 없음";
    }
}

void TransportGraph::addNode(const std::string& id, const std::string& name,
                              double lat, double lng) {
    if (id.empty() || !std::isfinite(lat) || !std::isfinite(lng)
        || lat < -90 || lat > 90 || lng < -180 || lng > 180)
        throw std::invalid_argument("Invalid node id or coordinates: " + id);
    const auto previous=nodes.find(id);
    const bool moved=previous!=nodes.end() && (previous->second.lat!=lat || previous->second.lng!=lng);
    // Invalidate before a mutation that could throw partway through allocation.
    structuralToken = std::make_shared<const char>(0);
    nodes[id] = {id, name, lat, lng};
    if (adjacency.find(id) == adjacency.end()) {
        adjacency[id] = {};
    }
    if (moved) rebuildTimeLowerBound();
}

void TransportGraph::addBikeStation(const std::string& id, const std::string& name,
                                    double lat, double lng, int available,
                                    bool returnAllowed, bool returnKnown) {
    if (available < 0) throw std::invalid_argument("Negative bike availability: " + id);
    addNode(id, name, lat, lng);
    auto& station = nodes.at(id);
    station.bikeStation = true;
    station.availableBikes = available;
    station.bikeReturnAllowed = returnAllowed;
    station.bikeReturnKnown = returnKnown;
}

void TransportGraph::addEdge(const std::string& from, const std::string& to,
                              Mode mode, int cost, int time, double distance,
                              const std::string& routeId, BikeAction bikeAction) {
    if (cost < 0 || time < 0 || !std::isfinite(distance) || distance < 0)
        throw std::invalid_argument("Edge resources must be finite and nonnegative");
    if (bikeAction != BikeAction::NONE && mode != Mode::BIKE)
        throw std::invalid_argument("Bike actions require BIKE mode");
    if (nodes.find(from) == nodes.end()) {
        std::cerr << "[경고] 노드 없음: " << from << "\n";
        return;
    }
    if (nodes.find(to) == nodes.end()) {
        std::cerr << "[경고] 노드 없음: " << to << "\n";
        return;
    }
    if ((bikeAction == BikeAction::RENT || bikeAction == BikeAction::RETURN)
        && (from != to || !nodes.at(from).bikeStation))
        throw std::invalid_argument("Rent/return actions require a station self-loop");
    if (bikeAction == BikeAction::RIDE
        && (!nodes.at(from).bikeStation || !nodes.at(to).bikeStation))
        throw std::invalid_argument("Bike rides require station endpoints");
    structuralToken = std::make_shared<const char>(0);
    adjacency[from].push_back({to, mode, cost, time, distance, routeId, bikeAction, {}, ""});
    updateTimeLowerBound(nodes.at(from),nodes.at(to),time);
}

void TransportGraph::replaceEdgeResources(
    const std::string& from, const std::string& to, Mode mode,
    BikeAction bikeAction, int cost, int time, double distance,
    const std::vector<GeoPoint>& geometry, const std::string& routingSource,
    const std::string& routeId) {
    if (cost < 0 || time < 0 || !std::isfinite(distance) || distance < 0
        || routingSource.empty() || geometry.size() < 2)
        throw std::invalid_argument("Invalid routed edge resources");
    for (const auto& point : geometry)
        if (!std::isfinite(point.lat) || !std::isfinite(point.lng)
            || point.lat < -90 || point.lat > 90 || point.lng < -180 || point.lng > 180)
            throw std::invalid_argument("Invalid routed edge geometry");

    const auto adjacencyIt = adjacency.find(from);
    if (adjacencyIt == adjacency.end())
        throw std::invalid_argument("Routed edge source does not exist: " + from);
    Edge* match = nullptr;
    for (auto& edge : adjacencyIt->second) {
        if (edge.to != to || edge.mode != mode || edge.bikeAction != bikeAction
            || edge.routeId != routeId) continue;
        if (match) throw std::invalid_argument("Routed edge match is ambiguous: " + from + " -> " + to);
        match = &edge;
    }
    if (!match) throw std::invalid_argument("Routed edge does not exist: " + from + " -> " + to);

    structuralToken = std::make_shared<const char>(0);
    match->cost = cost;
    match->time = time;
    match->distance = distance;
    match->geometry = geometry;
    match->routingSource = routingSource;
    rebuildTimeLowerBound();
}

int TransportGraph::removeUnroutedMovementEdges(bool walk, bool bike, bool taxi) {
    int removed = 0;
    for (auto& [from, edges] : adjacency) {
        (void)from;
        const auto previous = edges.size();
        edges.erase(std::remove_if(edges.begin(), edges.end(), [&](const Edge& edge) {
            const bool covered = (walk && edge.mode == Mode::WALK)
                || (taxi && edge.mode == Mode::TAXI)
                || (bike && edge.mode == Mode::BIKE
                    && edge.bikeAction != BikeAction::RENT
                    && edge.bikeAction != BikeAction::RETURN);
            return covered && edge.routingSource.empty();
        }), edges.end());
        removed += static_cast<int>(previous - edges.size());
    }
    if (removed) {
        structuralToken = std::make_shared<const char>(0);
        rebuildTimeLowerBound();
    }
    return removed;
}

void TransportGraph::updateTimeLowerBound(const Node& from,const Node& to,int time) {
    const double distance=nightway::geoDistance(from.lat,from.lng,to.lat,to.lng);
    if (distance>0) minimumTimeRate=std::min(minimumTimeRate,time/distance);
}

void TransportGraph::rebuildTimeLowerBound() {
    minimumTimeRate=std::numeric_limits<double>::infinity();
    for (const auto& [from,edges] : adjacency)
        for (const auto& edge : edges) updateTimeLowerBound(nodes.at(from),nodes.at(edge.to),edge.time);
}

double TransportGraph::timeLowerBoundMinutesPerKm() const {
    return std::isfinite(minimumTimeRate) ? minimumTimeRate : 0;
}

const Node* TransportGraph::getNode(const std::string& id) const {
    auto it = nodes.find(id);
    if (it == nodes.end()) return nullptr;
    return &it->second;
}

std::vector<Node> TransportGraph::getAllNodes() const {
    std::vector<Node> result;
    result.reserve(nodes.size());
    for (const auto& pair : nodes) {
        result.push_back(pair.second);
    }
    return result;
}

bool TransportGraph::hasEdge(const std::string& from, const std::string& to, Mode mode) const {
    auto it = adjacency.find(from);
    if (it == adjacency.end()) return false;

    for (const auto& edge : it->second) {
        if (edge.to == to && edge.mode == mode) return true;
    }
    return false;
}

const std::vector<Edge>& TransportGraph::getEdges(const std::string& id) const {
    auto it = adjacency.find(id);
    if (it == adjacency.end()) return emptyEdges;
    return it->second;
}

int TransportGraph::nodeCount() const {
    return nodes.size();
}

int TransportGraph::edgeCount() const {
    int count = 0;
    for (auto& pair : adjacency) {
        count += pair.second.size();
    }
    return count;
}

void TransportGraph::print() const {
    std::cout << "=== TransportGraph ===\n";
    std::cout << "노드: " << nodeCount() << "개, 엣지: " << edgeCount() << "개\n\n";

    for (auto& pair : adjacency) {
        const Node* node = getNode(pair.first);
        std::cout << "[" << node->name << " (" << pair.first << ")]\n";
        for (auto& edge : pair.second) {
            const Node* to = getNode(edge.to);
            std::cout << "  → " << to->name
                      << " | " << modeToString(edge.mode)
                      << " | " << edge.cost << "원"
                      << " | " << edge.time << "분"
                      << " | " << edge.distance << "km\n";
        }
    }
}
