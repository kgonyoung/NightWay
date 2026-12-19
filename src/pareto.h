#pragma once
#include "search_core.h"

// Exact cost/time frontier among feasible routes in this graph, unless complete
// is false because the explicit safety limit was reached. One route per metric pair.
inline nightway::SearchResults paretoSearch(const TransportGraph& graph,
    const std::string& start, const std::string& end, int budget, int maxWalkTime,
    std::size_t labelLimit = 100000,const nightway::SearchTiming* timing = nullptr) {
    return nightway::searchPaths(graph, start, end, budget, maxWalkTime,
                                 "cost", false, true, labelLimit,nullptr,timing);
}
