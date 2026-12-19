#include "dijkstra.h"
#include "search_core.h"
#include <iostream>

void PathResult::print() const {
    std::cout << "총 비용: " << totalCost << "원 | 총 시간: " << totalTime
              << "분 | 총 거리: " << totalDistance << "km\n경로:\n";
    for (const auto& step : steps) {
        std::cout << "  " << step.fromName << " → " << step.toName
                  << " [" << modeToString(step.mode)
                  << (step.routeId.empty() ? "" : " " + step.routeId)
                  << (step.mode == Mode::BUS ? (step.busBoarding ? " 탑승" : " 계속 탑승") : "")
                  << (step.bikeAction == BikeAction::NONE ? "" : " " + bikeActionToString(step.bikeAction))
                  << "] " << step.cost << "원 " << step.time << "분";
        if (step.waitTime) std::cout << " (버스 대기 " << step.waitTime << "분 포함)";
        std::cout << '\n';
    }
}
void PathResult::printStats() const {
    std::cout << "  [성능] 확장 라벨: " << visitedCount << "개 | 실행 시간: " << elapsedUs << "μs\n";
}
PathResult* dijkstra(const TransportGraph& graph, const std::string& start,
                     const std::string& end, int budget, int maxWalkTime,
                     const std::string& sortBy) {
    return nightway::shortestPath(graph, start, end, budget, maxWalkTime, sortBy, false);
}
