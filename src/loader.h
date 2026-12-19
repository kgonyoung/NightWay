#pragma once
#include <string>
#include "graph.h"

// nightbus.json을 읽어서 그래프에 노드/엣지 추가
// 정류소 → 노드, 인접 정류소 간 → 버스 엣지
// Returns the dataset's configured boarding fare for use by demo connections.
int loadNightBus(TransportGraph& graph, const std::string& jsonPath);

// bike_stations.json을 읽어서 그래프에 노드/엣지 추가
// 기준 노드(baseNodeId) 반경 radiusKm 이내 정류소만 추가
// 기준 노드 ↔ 따릉이 정류소 간 도보 엣지 연결
// 대여 0대인 곳도 반납 목적지로 포함. 반납 상태 미제공 시 허용 가정.
// 대여/반납 self-loop와 대여소 간 자전거 이동 엣지를 생성한다.
void loadBikeStations(TransportGraph& graph,
                      const std::string& jsonPath,
                      const std::string& baseNodeId,
                      double radiusKm = 1.0);

void loadBikeStations(TransportGraph& graph,
                      const std::string& jsonPath,
                      const std::vector<std::string>& baseNodeIds,
                      double radiusKm = 1.0, double rideRadiusKm = 3.0);

// 검증된 라우팅 캐시의 거리·시간·형상을 기존 간선에 원자적으로 반영한다.
void loadRoutedEdgeMetrics(TransportGraph& graph, const std::string& jsonPath,
                           bool strictRoadCoverage = false, bool addTripEdges = false);
