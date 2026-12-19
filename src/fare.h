#pragma once
#include <string>
#include "graph.h"

struct FareTransition {
    int chargedCost;
    std::string activeBusRoute;
    bool busBoarding;
};

// Prototype policy: charge each new boarding in full, with no transfer discount.
// Only consecutive BUS edges of the same identified service share one fare.
// Leaving the bus (including WALK) ends the ride. Unknown services remain per-edge.
inline FareTransition transitionFare(const std::string& activeBusRoute, const Edge& edge) {
    if (edge.mode != Mode::BUS) return {edge.cost, "", false};
    const bool continuation = !edge.routeId.empty() && activeBusRoute == edge.routeId;
    return {continuation ? 0 : edge.cost, edge.routeId, !continuation};
}
