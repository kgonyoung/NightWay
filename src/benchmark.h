#pragma once
#include "pareto.h"
#include <cmath>
#include <set>
#include <stdexcept>

namespace nightway::benchmark {
using Metrics=std::pair<int,int>;
inline std::set<Metrics> metrics(const SearchResults& result) {
    std::set<Metrics> values;
    for (const auto& path : result.paths) values.emplace(path.totalCost,path.totalTime);
    return values;
}
inline void verify(const SearchResults& cost, const SearchResults& time,
                   const SearchResults& aCost, const SearchResults& aTime,
                   const SearchResults& frontier) {
    if (!frontier.complete) throw std::runtime_error("Pareto comparison requires a complete frontier");
    const auto pairs=metrics(frontier);
    if (pairs.size()!=frontier.paths.size()) throw std::runtime_error("Duplicate frontier metrics");
    int previousCost=-1; long long previousTime=std::numeric_limits<long long>::max();
    for (const auto& [c,t] : pairs) {
        if (c<=previousCost || t>=previousTime) throw std::runtime_error("Dominated frontier metrics");
        previousCost=c; previousTime=t;
    }
    std::set<Metrics> expectedCost,expectedTime;
    if (!pairs.empty()) {
        expectedCost.insert(*pairs.begin());
        expectedTime.insert(*std::min_element(pairs.begin(),pairs.end(),[](auto a,auto b) {
            return a.second!=b.second ? a.second<b.second : a.first<b.first;
        }));
    }
    if (metrics(cost)!=expectedCost || metrics(aCost)!=expectedCost
        || metrics(time)!=expectedTime || metrics(aTime)!=expectedTime)
        throw std::runtime_error("Dijkstra/A* outcomes disagree with Pareto objective minima");
}
inline void verifyPath(const PathResult& path, const std::string& start,
                       const std::string& end, int budget, int maxWalk) {
    long long cost=0,time=0,walk=0; double distance=0; std::string node=start;
    for (const auto& step : path.steps) {
        if (step.fromId!=node) throw std::runtime_error("Disconnected benchmark path");
        node=step.toId; cost+=step.cost; time+=step.time; distance+=step.distance;
        if (step.mode==Mode::WALK) walk+=step.time;
    }
    if (node!=end || cost!=path.totalCost || time!=path.totalTime || cost>budget || walk>maxWalk
        || !std::isfinite(distance) || !std::isfinite(path.totalDistance)
        || std::abs(distance-path.totalDistance)>1e-8)
        throw std::runtime_error("Benchmark path violates totals or query constraints");
}
}
