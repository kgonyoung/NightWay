#pragma once
#include "search_core.h"

namespace nightway {
inline SearchResults altSearch(const TransportGraph& graph,const LandmarkIndex& index,
                              const std::string& start,const std::string& end,
                              int budget,int maxWalkTime,const SearchTiming* timing = nullptr) {
    return searchPaths(graph,start,end,budget,maxWalkTime,"time",true,false,
                       std::numeric_limits<std::size_t>::max(),&index,timing);
}
}
