#pragma once
#include <vector>
#include <string>
#include <unordered_map>
#include "graph.h"

// =====================
// 경로 한 단계
// =====================
struct Step {
    std::string fromId;
    std::string fromName;
    std::string toId;
    std::string toName;
    Mode mode;
    int cost;
    int time;
    double distance;
    std::string routeId = "";
    bool busBoarding = false;
    BikeAction bikeAction = BikeAction::NONE;
    int waitTime = 0; // Included in time; zero in the legacy static model.
    std::vector<GeoPoint> geometry;
    std::string routingSource = "";
};

// =====================
// 경로 탐색 결과
// =====================
struct PathResult {
    int totalCost;
    int totalTime;
    double totalDistance;
    std::vector<Step> steps;
    int visitedCount = 0;   // 확장한 상태/라벨 수 (고유 노드 수가 아님)
    long long elapsedUs = 0; // 실행 시간 (마이크로초)

    void print() const;
    void printStats() const; // 성능 통계 출력
};

// =====================
// Modified Dijkstra
// =====================
PathResult* dijkstra(
    const TransportGraph& graph,
    const std::string& start,
    const std::string& end,
    int budget,
    int maxWalkTime,
    const std::string& sortBy
);
