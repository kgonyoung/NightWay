#include <iostream>
#include <cassert>
#include "../src/graph.h"
#include "../src/dijkstra.h"
#include "../src/astar.h"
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

    graph.addEdge("start", "merge", Mode::WALK, 0, 4, 0.25);
    graph.addEdge("start", "transfer", Mode::BUS, 1, 2, 0.50);
    graph.addEdge("transfer", "merge", Mode::BUS, 1, 3, 0.50);
    graph.addEdge("merge", "goal", Mode::WALK, 0, 2, 0.10);
    return graph;
}

TransportGraph buildCostHeuristicRegressionGraph() {
    TransportGraph graph;
    graph.addNode("start", "출발", 37.0, 127.00);
    graph.addNode("walk_mid", "도보 중간점", 37.0, 127.01);
    graph.addNode("goal", "도착", 37.0, 127.02);

    // 양의 거리 기반 비용 휴리스틱은 walk_mid의 실제 잔여 비용 0을
    // 과대추정하여, 아래 100원 직행을 먼저 반환할 수 있다.
    graph.addEdge("start", "goal", Mode::TAXI, 100, 5, 1.78);
    graph.addEdge("start", "walk_mid", Mode::WALK, 0, 17, 0.89);
    graph.addEdge("walk_mid", "goal", Mode::WALK, 0, 17, 0.89);
    return graph;
}

int main() {
    TransportGraph graph = buildTestGraph();
    std::cout << "=== A* 검증 테스트 ===\n\n";

    // 1. 최저가 - Dijkstra와 동일한 결과여야 함
    {
        PathResult* r = astar(graph, "konkuk", "ilsan", 40000, 30, "cost");
        printTest("최저가 경로 존재",    r != nullptr);
        printTest("최저가 비용 19500원", r && r->totalCost == 19500);
        printTest("최저가 3단계",        r && r->steps.size() == 3);
        printTest("첫 단계 도보",        r && !r->steps.empty() && r->steps[0].mode == Mode::WALK);
        printTest("마지막 단계 택시",    r && !r->steps.empty() && r->steps.back().mode == Mode::TAXI);
        if (r) delete r;
    }

    // 2. 최단시간 - Dijkstra와 동일한 결과여야 함
    {
        PathResult* r = astar(graph, "konkuk", "ilsan", 40000, 30, "time");
        printTest("최단시간 경로 존재",  r != nullptr);
        printTest("최단시간 50분",       r && r->totalTime == 50);
        printTest("최단시간 1단계",      r && r->steps.size() == 1);
        printTest("택시 직행",           r && !r->steps.empty() && r->steps[0].mode == Mode::TAXI);
        if (r) delete r;
    }

    // 3. 예산 제약
    {
        PathResult* r1 = astar(graph, "konkuk", "ilsan", 5000,  30, "cost");
        PathResult* r2 = astar(graph, "konkuk", "ilsan", 19500, 30, "cost");
        printTest("예산 5000원 → 경로 없음",  r1 == nullptr);
        printTest("예산 19500원 → 경로 있음", r2 != nullptr);
        printTest("예산 딱 맞게 사용",        r2 && r2->totalCost == 19500);
        if (r1) delete r1;
        if (r2) delete r2;
    }

    // 4. 도보 시간 제한
    {
        PathResult* r = astar(graph, "konkuk", "ilsan", 40000, 5, "cost");
        printTest("도보 5분 제한 → 경로 있음", r != nullptr);
        bool hasBike = false;
        if (r) for (auto& s : r->steps) if (s.mode == Mode::BIKE) hasBike = true;
        printTest("따릉이 포함 경로", hasBike);
        if (r) delete r;
    }

    // 5. 엣지 케이스
    {
        PathResult* r1 = astar(graph, "konkuk", "konkuk",   40000, 30, "cost");
        PathResult* r2 = astar(graph, "konkuk", "isolated", 40000, 30, "cost");
        printTest("출발=도착 → 비용 0",    r1 && r1->totalCost == 0);
        printTest("출발=도착 → 단계 없음", r1 && r1->steps.empty());
        printTest("고립 노드 → 경로 없음", r2 == nullptr);
        if (r1) delete r1;
        if (r2) delete r2;
    }

    // 6. A* vs Dijkstra 결과 일치 검증
    {
        std::cout << "\n--- A* vs Dijkstra 결과 비교 ---\n";

        PathResult* dijk = dijkstra(graph, "konkuk", "ilsan", 40000, 30, "cost");
        PathResult* ast  = astar   (graph, "konkuk", "ilsan", 40000, 30, "cost");
        printTest("비용 기준: 동일한 totalCost", dijk && ast && dijk->totalCost == ast->totalCost);
        printTest("비용 기준: 동일한 totalTime", dijk && ast && dijk->totalTime == ast->totalTime);
        printTest("비용 기준: 동일한 단계 수",   dijk && ast && dijk->steps.size() == ast->steps.size());
        if (dijk) delete dijk;
        if (ast)  delete ast;

        dijk = dijkstra(graph, "konkuk", "ilsan", 40000, 30, "time");
        ast  = astar   (graph, "konkuk", "ilsan", 40000, 30, "time");
        printTest("시간 기준: 동일한 totalCost", dijk && ast && dijk->totalCost == ast->totalCost);
        printTest("시간 기준: 동일한 totalTime", dijk && ast && dijk->totalTime == ast->totalTime);
        printTest("시간 기준: 동일한 단계 수",   dijk && ast && dijk->steps.size() == ast->steps.size());
        if (dijk) delete dijk;
        if (ast)  delete ast;
    }

    // 7. 같은 노드에 cost/time/walkTime 비지배 라벨을 함께 유지해야 한다.
    {
        TransportGraph regression = buildWalkResourceRegressionGraph();
        PathResult* byCost = astar(regression, "start", "goal", 10, 5, "cost");
        PathResult* byTime = astar(regression, "start", "goal", 10, 5, "time");

        printTest("도보 자원 회귀(비용): 경로 존재", byCost != nullptr);
        printTest("도보 자원 회귀(비용): 비용 2", byCost && byCost->totalCost == 2);
        printTest("도보 자원 회귀(시간): 경로 존재", byTime != nullptr);
        printTest("도보 자원 회귀(시간): 시간 7분", byTime && byTime->totalTime == 7);

        delete byCost;
        delete byTime;
    }

    // 8. 무료 도보가 있으면 비용 휴리스틱의 유일한 보편적 하한은 0이다.
    {
        TransportGraph regression = buildCostHeuristicRegressionGraph();
        PathResult* dijk = dijkstra(regression, "start", "goal", 100, 34, "cost");
        PathResult* ast = astar(regression, "start", "goal", 100, 34, "cost");

        const Node* startNode = regression.getNode("start");
        const Node* goalNode = regression.getNode("goal");
        printTest("비용 휴리스틱은 admissible h=0", heuristicCost(startNode, goalNode) == 0.0);
        printTest("비용 휴리스틱 회귀: A* 비용 0", ast && ast->totalCost == 0);
        printTest("비용 휴리스틱 회귀: Dijkstra와 일치",
                  dijk && ast && dijk->totalCost == ast->totalCost);
        printTest("비용 휴리스틱 회귀: 도보 2단계", ast && ast->steps.size() == 2);

        delete dijk;
        delete ast;
    }

    checkBusFares(astar, printTest);
    std::cout << "\n=== 테스트 완료: 실패 " << failedTests << "개 ===\n";
    return failedTests == 0 ? 0 : 1;
}
