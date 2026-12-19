#include <iostream>
#include <cassert>
#include "../src/graph.h"
#include "../src/dijkstra.h"
#include "bus_fare_cases.h"

int failedTests = 0;

TransportGraph buildTestGraph() {
    TransportGraph graph;
    graph.addNode("konkuk",    "건대입구역",          37.5403, 127.0695);
    graph.addNode("bike_1",    "건대입구 따릉이",     37.5410, 127.0700);
    graph.addNode("nbus_stop", "광진구청 버스정류장", 37.5383, 127.0819);
    graph.addNode("sinchon",   "신촌역",              37.5553, 126.9366);
    graph.addNode("ilsan",     "일산",                37.6658, 126.7756);
    graph.addNode("isolated",  "고립된 노드",         37.0000, 127.0000);
    graph.addEdge("konkuk",    "bike_1",    Mode::WALK, 0,     2,  0.15);
    graph.addEdge("bike_1",    "konkuk",    Mode::WALK, 0,     2,  0.15);
    graph.addEdge("konkuk",    "nbus_stop", Mode::WALK, 0,     10, 0.8);
    graph.addEdge("nbus_stop", "konkuk",    Mode::WALK, 0,     10, 0.8);
    graph.addEdge("bike_1",    "nbus_stop", Mode::BIKE, 1000,  8,  1.2);
    graph.addEdge("nbus_stop", "sinchon",   Mode::BUS,  1500,  40, 12.0);
    graph.addEdge("sinchon",   "ilsan",     Mode::TAXI, 18000, 30, 22.0);
    graph.addEdge("konkuk",    "ilsan",     Mode::TAXI, 35000, 50, 40.0);
    return graph;
}

void printTest(const std::string& label, bool passed) {
    std::cout << (passed ? "✅ PASS" : "❌ FAIL")
              << " | " << label << "\n";
    if (!passed) failedTests++;
}

TransportGraph buildWalkResourceRegressionGraph() {
    TransportGraph graph;
    graph.addNode("start", "출발", 37.0, 127.0);
    graph.addNode("transfer", "환승", 37.0, 127.0);
    graph.addNode("merge", "합류", 37.0, 127.0);
    graph.addNode("goal", "도착", 37.0, 127.0);

    // 더 싸고 빠르게 merge에 도착하지만 도보 여유를 소진하는 라벨
    graph.addEdge("start", "merge", Mode::WALK, 0, 4, 0.25);

    // 비용/시간은 더 들지만 이후 도보를 완료할 수 있는 유일한 라벨
    graph.addEdge("start", "transfer", Mode::BUS, 1, 2, 0.50);
    graph.addEdge("transfer", "merge", Mode::BUS, 1, 3, 0.50);
    graph.addEdge("merge", "goal", Mode::WALK, 0, 2, 0.10);
    return graph;
}

int main() {
    TransportGraph graph = buildTestGraph();
    std::cout << "=== Dijkstra 검증 테스트 ===\n\n";

    // 1. 최저가
    {
        PathResult* r = dijkstra(graph, "konkuk", "ilsan", 40000, 30, "cost");
        printTest("최저가 경로 존재",     r != nullptr);
        printTest("최저가 비용 19500원",  r && r->totalCost == 19500);
        printTest("최저가 3단계",         r && r->steps.size() == 3);
        printTest("첫 단계 도보",         r && !r->steps.empty() && r->steps[0].mode == Mode::WALK);
        printTest("마지막 단계 택시",     r && !r->steps.empty() && r->steps.back().mode == Mode::TAXI);
        if (r) delete r;
    }

    // 2. 최단시간
    {
        PathResult* r = dijkstra(graph, "konkuk", "ilsan", 40000, 30, "time");
        printTest("최단시간 경로 존재",   r != nullptr);
        printTest("최단시간 50분",        r && r->totalTime == 50);
        printTest("최단시간 1단계",       r && r->steps.size() == 1);
        printTest("택시 직행",            r && !r->steps.empty() && r->steps[0].mode == Mode::TAXI);
        if (r) delete r;
    }

    // 3. 예산 제약
    {
        PathResult* r1 = dijkstra(graph, "konkuk", "ilsan", 5000,  30, "cost");
        PathResult* r2 = dijkstra(graph, "konkuk", "ilsan", 19500, 30, "cost");
        printTest("예산 5000원 → 경로 없음",  r1 == nullptr);
        printTest("예산 19500원 → 경로 있음", r2 != nullptr);
        printTest("예산 딱 맞게 사용",        r2 && r2->totalCost == 19500);
        if (r1) delete r1;
        if (r2) delete r2;
    }

    // 4. 도보 시간 제한
    {
        PathResult* r = dijkstra(graph, "konkuk", "ilsan", 40000, 5, "cost");
        printTest("도보 5분 제한 → 경로 있음", r != nullptr);
        bool hasBike = false;
        if (r) for (auto& s : r->steps) if (s.mode == Mode::BIKE) hasBike = true;
        printTest("따릉이 포함 경로", hasBike);
        if (r) delete r;
    }

    // 5. 엣지 케이스
    {
        PathResult* r1 = dijkstra(graph, "konkuk", "konkuk",   40000, 30, "cost");
        PathResult* r2 = dijkstra(graph, "konkuk", "isolated", 40000, 30, "cost");
        printTest("출발=도착 → 비용 0",    r1 && r1->totalCost == 0);
        printTest("출발=도착 → 단계 없음", r1 && r1->steps.empty());
        printTest("고립 노드 → 경로 없음", r2 == nullptr);
        if (r1) delete r1;
        if (r2) delete r2;
    }

    // 6. 같은 노드의 비지배 라벨에서 도보 자원을 누락하면 유효 경로를 잃는다.
    {
        TransportGraph regression = buildWalkResourceRegressionGraph();
        PathResult* byCost = dijkstra(regression, "start", "goal", 10, 5, "cost");
        PathResult* byTime = dijkstra(regression, "start", "goal", 10, 5, "time");

        printTest("도보 자원 회귀(비용): 경로 존재", byCost != nullptr);
        printTest("도보 자원 회귀(비용): 비용 2", byCost && byCost->totalCost == 2);
        printTest("도보 자원 회귀(비용): 3단계", byCost && byCost->steps.size() == 3);
        printTest("도보 자원 회귀(시간): 경로 존재", byTime != nullptr);
        printTest("도보 자원 회귀(시간): 시간 7분", byTime && byTime->totalTime == 7);

        delete byCost;
        delete byTime;
    }

    checkBusFares(dijkstra, printTest);
    std::cout << "\n=== 테스트 완료: 실패 " << failedTests << "개 ===\n";
    return failedTests == 0 ? 0 : 1;
}
