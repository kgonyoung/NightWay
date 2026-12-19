#pragma once
#include <vector>
#include <string>
#include <unordered_map>
#include "graph.h"
#include "dijkstra.h"  // Step, PathResult 재사용

// =====================
// 휴리스틱 함수
// 두 노드 간 직선거리 기반 추정값 계산
// =====================

// 위도/경도 → 직선거리 (km), Haversine 근사
double haversineDistance(double lat1, double lng1, double lat2, double lng2);

// 그래프 정보가 없는 독립 함수는 h=0. 실제 A*는 전체 엣지로부터
// 안전한 최소 분/km 하한을 계산해 직선거리와 곱한다.
double heuristicTime(const Node* from, const Node* goal);

// 비용 기준 휴리스틱: 도보가 0원이므로 안전한 하한 h=0 사용
// 따라서 비용 기준 A*는 Dijkstra와 동일한 우선순위를 사용
double heuristicCost(const Node* from, const Node* goal);

// =====================
// A* 알고리즘
// 휴리스틱으로 탐색 방향을 목적지로 유도
// 나머지 제약(budget, maxWalkTime, Pareto)은 Dijkstra와 동일
// =====================
PathResult* astar(
    const TransportGraph& graph,
    const std::string& start,
    const std::string& end,
    int budget,           // 최대 예산 (원)
    int maxWalkTime,      // 최대 도보 시간 (분)
    const std::string& sortBy  // "cost" or "time"
);
