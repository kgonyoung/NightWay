#include "astar.h"
#include "search_core.h"
double haversineDistance(double lat1, double lng1, double lat2, double lng2) {
    return nightway::geoDistance(lat1, lng1, lat2, lng2);
}
double heuristicTime(const Node* from, const Node* goal) {
    // Without graph travel times, zero is the only universally safe bound.
    (void)from; (void)goal;
    return 0;
}
double heuristicCost(const Node* from, const Node* goal) {
    (void)from; (void)goal;
    return 0;
}
PathResult* astar(const TransportGraph& graph, const std::string& start,
                  const std::string& end, int budget, int maxWalkTime,
                  const std::string& sortBy) {
    return nightway::shortestPath(graph, start, end, budget, maxWalkTime, sortBy, true);
}
