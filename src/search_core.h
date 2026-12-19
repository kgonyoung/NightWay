#pragma once
#include "dijkstra.h"
#include "mobility.h"
#include "geo.h"
#include "landmarks.h"
#include "timetable.h"
#include <algorithm>
#include <chrono>
#include <cmath>
#include <limits>
#include <queue>
#include <memory>

namespace nightway {
struct ResourceLabel {
    int cost = 0;
    int time = 0;
    int walkTime = 0;
    MobilityState mobility;
};
using LabelFrontiers = std::unordered_map<std::string, std::vector<ResourceLabel>>;
inline bool dominates(const ResourceLabel& lhs, const ResourceLabel& rhs) {
    return lhs.mobility.activeBusRoute == rhs.mobility.activeBusRoute
        && lhs.mobility.bikeRented == rhs.mobility.bikeRented
        && lhs.cost <= rhs.cost && lhs.time <= rhs.time && lhs.walkTime <= rhs.walkTime
        && lhs.mobility.bikeRideTime <= rhs.mobility.bikeRideTime;
}
inline bool insertIfNondominated(LabelFrontiers& frontiers, const std::string& node,
                                const ResourceLabel& candidate) {
    auto& labels = frontiers[node];
    for (const auto& label : labels) if (dominates(label, candidate)) return false;
    labels.erase(std::remove_if(labels.begin(), labels.end(), [&](const ResourceLabel& label) {
        return dominates(candidate, label);
    }), labels.end());
    labels.push_back(candidate);
    return true;
}
inline bool isActiveLabel(const LabelFrontiers& frontiers, const std::string& node,
                          const ResourceLabel& candidate) {
    const auto it = frontiers.find(node);
    if (it == frontiers.end()) return false;
    for (const auto& label : it->second)
        if (dominates(label, candidate) && dominates(candidate, label)) return true;
    return false;
}
// Every edge takes at least rate * endpoint straight-line km. Triangle inequality
// yields an admissible bound, including synthetic edges faster than 60 km/h.
inline double minimumMinutesPerKm(const TransportGraph& graph) {
    return graph.timeLowerBoundMinutesPerKm();
}
struct PathTrace {
    Step step;
    std::shared_ptr<const PathTrace> previous;
};
inline std::vector<Step> reconstructPath(std::shared_ptr<const PathTrace> trace, bool extendedTickets) {
    std::vector<Step> steps;
    for (; trace; trace = trace->previous) steps.push_back(trace->step);
    std::reverse(steps.begin(), steps.end());
    if (extendedTickets) {
        Step* rental = nullptr;
        for (auto& step : steps) {
            if (step.bikeAction == BikeAction::RENT) rental = &step;
            // The search learns the required ticket on the ride. Show its full price at rental.
            if (rental && step.bikeAction == BikeAction::RIDE) {
                rental->cost += step.cost;
                step.cost = 0;
            }
            if (step.bikeAction == BikeAction::RETURN) rental = nullptr;
        }
    }
    return steps;
}
struct SearchState {
    long long priority;
    ResourceLabel resources;
    double distance;
    std::string node;
    std::shared_ptr<const PathTrace> trace;
    std::size_t sequence;
};
struct SearchOrder {
    bool byTime;
    bool operator()(const SearchState& a, const SearchState& b) const {
        if (a.priority != b.priority) return a.priority > b.priority;
        const int aOther = byTime ? a.resources.cost : a.resources.time;
        const int bOther = byTime ? b.resources.cost : b.resources.time;
        if (aOther != bOther) return aOther > bOther;
        return a.sequence > b.sequence;
    }
};
struct SearchResults {
    std::vector<PathResult> paths;
    bool complete = true;
    int expandedLabels = 0;
    std::size_t generatedLabels = 0;
    long long elapsedUs = 0;
    long long heuristicSetupUs = 0;
};
inline bool dominatedByGoal(const std::vector<PathResult>& goals, int cost, int time) {
    return std::any_of(goals.begin(), goals.end(), [&](const PathResult& goal) {
        return goal.totalCost <= cost && goal.totalTime <= time;
    });
}
inline SearchResults searchPaths(const TransportGraph& graph, const std::string& start,
                               const std::string& end, int budget, int maxWalkTime,
                               const std::string& sortBy, bool useHeuristic,
                               bool collectPareto = false,
                               std::size_t labelLimit = std::numeric_limits<std::size_t>::max(),
                               const LandmarkIndex* landmarks = nullptr,
                               const SearchTiming* timing = nullptr) {
    SearchResults results;
    if (!graph.getNode(start) || !graph.getNode(end) || budget < 0 || maxWalkTime < 0
        || (sortBy != "cost" && sortBy != "time")) return results;
    if (labelLimit == 0) { results.complete = false; return results; }
    const auto started = std::chrono::steady_clock::now();
    const bool byTime = sortBy == "time";
    if (landmarks && (!byTime || !useHeuristic || !landmarks->matches(graph)))
        throw std::invalid_argument("ALT requires a matching graph index and time objective");
    if (timing && (!timing->timetable || !timing->timetable->matches(graph)
        || timing->departureServiceMinute<0 || timing->departureServiceMinute>2879))
        throw std::invalid_argument("Scheduled search requires matching timetable and a valid departure");
    const Node* goal = graph.getNode(end);
    double rate = 0;
    if (useHeuristic && byTime) {
        const auto setupStarted = std::chrono::steady_clock::now();
        rate = minimumMinutesPerKm(graph);
        results.heuristicSetupUs = std::chrono::duration_cast<std::chrono::microseconds>(
            std::chrono::steady_clock::now()-setupStarted).count();
    }
    const auto heuristic = [&](const std::string& id) -> long long {
        const Node* node = graph.getNode(id);
        const double estimate = rate * geoDistance(node->lat, node->lng, goal->lat, goal->lng);
        const auto geometric=static_cast<long long>(std::min(estimate * (1-1e-12),
                                              static_cast<double>(std::numeric_limits<int>::max())));
        return landmarks ? std::max(geometric,std::min(landmarks->lowerBound(id,end),
                           static_cast<long long>(std::numeric_limits<int>::max()))) : geometric;
    };
    std::priority_queue<SearchState, std::vector<SearchState>, SearchOrder> queue(SearchOrder{byTime});
    LabelFrontiers frontiers;
    std::size_t sequence = 0;
    ResourceLabel initial;
    insertIfNondominated(frontiers, start, initial);
    queue.push({heuristic(start), initial, 0, start, {}, sequence++});
    int expanded = 0;
    while (!queue.empty()) {
        SearchState current = queue.top();
        queue.pop();
        const auto& cur = current.resources;
        if (!isActiveLabel(frontiers, current.node, cur)) continue;
        if (current.node == end && !cur.mobility.bikeRented) {
            if (!dominatedByGoal(results.paths, cur.cost, cur.time)) {
                results.paths.erase(std::remove_if(results.paths.begin(), results.paths.end(),
                    [&](const PathResult& goalPath) {
                        return cur.cost <= goalPath.totalCost && cur.time <= goalPath.totalTime;
                    }), results.paths.end());
                PathResult result;
                result.totalCost = cur.cost;
                result.totalTime = cur.time;
                result.totalDistance = current.distance;
                result.steps = reconstructPath(current.trace, graph.getBikeDataInfo().extendedTickets);
                results.paths.push_back(std::move(result));
            }
            if (!collectPareto) break;
            continue;
        }
        if (collectPareto && dominatedByGoal(results.paths, cur.cost, cur.time)) continue;
        ++expanded;
        for (const auto& edge : graph.getEdges(current.node)) {
            ResourceLabel next = cur;
            FareTransition fare;
            if (!transitionMobility(graph, current.node, cur.mobility, edge, next.mobility, fare)) continue;
            int wait=0;
            if (timing && fare.busBoarding) {
                const auto waiting=timing->timetable->waitingMinutes(edge.routeId,current.node,
                    static_cast<long long>(timing->departureServiceMinute)+cur.time);
                if (!waiting) continue;
                wait=*waiting;
            }
            const long long duration=static_cast<long long>(edge.time)+wait;
            if (fare.chargedCost > budget-cur.cost
                || duration > std::numeric_limits<int>::max()-cur.time
                || (edge.mode == Mode::WALK && edge.time > maxWalkTime-cur.walkTime)) continue;
            next.cost += fare.chargedCost;
            next.time += static_cast<int>(duration);
            if (edge.mode == Mode::WALK) next.walkTime += edge.time;
            if (collectPareto && dominatedByGoal(results.paths, next.cost, next.time)) continue;
            if (!insertIfNondominated(frontiers, edge.to, next)) continue;
            if (sequence >= labelLimit) { results.complete = false; break; }
            const Node* from = graph.getNode(current.node);
            const Node* to = graph.getNode(edge.to);
            Step step{current.node, from->name, edge.to, to->name, edge.mode,
                      fare.chargedCost, static_cast<int>(duration), edge.distance,
                      edge.mode == Mode::BUS ? edge.routeId : "", fare.busBoarding,
                      edge.bikeAction, wait, {}, ""};
            step.geometry = edge.geometry;
            step.routingSource = edge.routingSource;
            auto trace = std::make_shared<PathTrace>(PathTrace{std::move(step), current.trace});
            const long long priority = (byTime ? next.time : next.cost) + heuristic(edge.to);
            queue.push({priority, next, current.distance+edge.distance, edge.to,
                        std::move(trace), sequence++});
        }
        if (!results.complete) break;
    }
    results.expandedLabels = expanded;
    results.generatedLabels = sequence;
    results.elapsedUs = std::chrono::duration_cast<std::chrono::microseconds>(
        std::chrono::steady_clock::now() - started).count();
    std::sort(results.paths.begin(), results.paths.end(), [](const PathResult& a, const PathResult& b) {
        return a.totalCost != b.totalCost ? a.totalCost < b.totalCost : a.totalTime < b.totalTime;
    });
    for (auto& path : results.paths) {
        path.visitedCount = expanded;
        path.elapsedUs = results.elapsedUs;
    }
    return results;
}
inline PathResult* shortestPath(const TransportGraph& graph, const std::string& start,
                               const std::string& end, int budget, int maxWalkTime,
                               const std::string& sortBy, bool useHeuristic,
                               const SearchTiming* timing = nullptr) {
    auto results = searchPaths(graph, start, end, budget, maxWalkTime, sortBy, useHeuristic,false,
                              std::numeric_limits<std::size_t>::max(),nullptr,timing);
    return results.paths.empty() ? nullptr : new PathResult(std::move(results.paths.front()));
}
}
