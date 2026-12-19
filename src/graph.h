#pragma once
#include <vector>
#include <string>
#include <unordered_map>
#include <iostream>
#include <limits>
#include <memory>

enum class Mode {
    WALK,
    BUS,
    TAXI,
    BIKE
};

std::string modeToString(Mode mode);

// NONE retains compatibility with old, atomic bike trips in test/demo graphs.
enum class BikeAction { NONE, RENT, RIDE, RETURN };
std::string bikeActionToString(BikeAction action);

struct Node {
    std::string id;
    std::string name;
    double lat;
    double lng;
    bool bikeStation = false;
    int availableBikes = 0;
    bool bikeReturnAllowed = true;
    bool bikeReturnKnown = false;
};

struct GeoPoint {
    double lat;
    double lng;
};

struct Edge {
    std::string to;
    Mode mode;
    int cost;
    int time;
    double distance;
    // Nonempty only when a bus service is identified. Its cost is a boarding fare.
    std::string routeId = "";
    BikeAction bikeAction = BikeAction::NONE;
    std::vector<GeoPoint> geometry;
    std::string routingSource = "";
};

class TransportGraph {
public:
    // Copies may reuse an index until either copy changes. A retained token
    // cannot be recycled, unlike a counter or the graph object's address.
    using StructureToken = std::shared_ptr<const char>;
    const StructureToken& structureToken() const { return structuralToken; }
    struct BikeDataInfo {
        std::string fetchedAt;
        std::string source = "saved_station_snapshot";
        int loadedStations = 0;
        int unknownReturnStations = 0;
        bool extendedTickets = false;
    };
    struct BusDataInfo {
        std::string sourceDate;
        std::string sourceFile;
        std::string snapshotFingerprint;
        int loadedRoutes = 0;
        int loadedStopOccurrences = 0;
    };
    struct RoutingDataInfo {
        std::string provider;
        std::string generatedAt;
        int routedEdges = 0;
        int walkEdges = 0;
        int bikeEdges = 0;
        int taxiEdges = 0;
        bool strictRoadCoverage = false;
        int prunedFallbackEdges = 0;
    };
    void setBikeDataInfo(const BikeDataInfo& info) { bikeDataInfo = info; }
    const BikeDataInfo& getBikeDataInfo() const { return bikeDataInfo; }
    void setBusDataInfo(const BusDataInfo& info) { busDataInfo = info; }
    const BusDataInfo& getBusDataInfo() const { return busDataInfo; }
    void setRoutingDataInfo(const RoutingDataInfo& info) { routingDataInfo = info; }
    const RoutingDataInfo& getRoutingDataInfo() const { return routingDataInfo; }
    void addNode(const std::string& id, const std::string& name,
                 double lat, double lng);
    void addBikeStation(const std::string& id, const std::string& name,
                        double lat, double lng, int available,
                        bool returnAllowed = true, bool returnKnown = false);

    void addEdge(const std::string& from, const std::string& to,
                 Mode mode, int cost, int time, double distance,
                 const std::string& routeId = "",
                 BikeAction bikeAction = BikeAction::NONE);
    void replaceEdgeResources(const std::string& from, const std::string& to,
                              Mode mode, BikeAction bikeAction,
                              int cost, int time, double distance,
                              const std::vector<GeoPoint>& geometry,
                              const std::string& routingSource,
                              const std::string& routeId = "");
    int removeUnroutedMovementEdges(bool walk, bool bike, bool taxi);

    const Node* getNode(const std::string& id) const;
    std::vector<Node> getAllNodes() const;
    bool hasEdge(const std::string& from, const std::string& to, Mode mode) const;
    const std::vector<Edge>& getEdges(const std::string& id) const;
    // Eagerly maintained on graph changes. Const searches read it in O(1),
    // with no mutable/global cache and no dependence on another graph instance.
    double timeLowerBoundMinutesPerKm() const;

    int nodeCount() const;
    int edgeCount() const;
    void print() const;

private:
    StructureToken structuralToken = std::make_shared<const char>(0);
    void updateTimeLowerBound(const Node& from,const Node& to,int time);
    void rebuildTimeLowerBound();
    double minimumTimeRate=std::numeric_limits<double>::infinity();
    BikeDataInfo bikeDataInfo;
    BusDataInfo busDataInfo;
    RoutingDataInfo routingDataInfo;
    std::unordered_map<std::string, Node> nodes;
    std::unordered_map<std::string, std::vector<Edge>> adjacency;
    std::vector<Edge> emptyEdges;
};
