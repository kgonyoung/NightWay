#pragma once
#include "graph.h"

// Shared graph used by the CLI and in-process benchmarks. It always loads the
// validated official route-stop snapshot. NIGHTWAY_BUS_DATA remains available
// only as a test/deployment path override for data in the same schema.
TransportGraph buildGraph();

void connectGoyangPlaces(TransportGraph& graph);

inline constexpr char HOME_NODE_ID[] = "NIGHTWAY_HOME";
void connectHome(TransportGraph& graph, double lat, double lng, int maxWalkTime);

// Add query-specific taxi and bike connections before the searches run.
std::string connectTripModes(TransportGraph& graph, const std::string& start,
                             const std::string& end, const std::string& roadCache, bool allowBike = true);
