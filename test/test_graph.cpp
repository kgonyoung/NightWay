#include <iostream>
#include <string>
#include "../src/graph.h"

namespace {

int failedTests = 0;

void check(const std::string& label, bool passed) {
    std::cout << (passed ? "✅ PASS" : "❌ FAIL")
              << " | " << label << "\n";
    if (!passed) {
        ++failedTests;
    }
}

}  // namespace

int main() {
    TransportGraph graph;

    graph.addNode("konkuk",    "건대입구역",          37.5403, 127.0695);
    graph.addNode("guui",      "구의역",              37.5373, 127.0946);
    graph.addNode("bike_1",    "건대입구 따릉이",     37.5410, 127.0700);
    graph.addNode("nbus_stop", "광진구청 버스정류장", 37.5383, 127.0819);
    graph.addNode("sinchon",   "신촌역",              37.5553, 126.9366);
    graph.addNode("ilsan",     "일산",                37.6658, 126.7756);

    // 도보 (양방향 — 두 번 호출)
    graph.addEdge("konkuk",    "bike_1",    Mode::WALK, 0,     2,  0.15);
    graph.addEdge("bike_1",    "konkuk",    Mode::WALK, 0,     2,  0.15);
    graph.addEdge("konkuk",    "nbus_stop", Mode::WALK, 0,     10, 0.8);
    graph.addEdge("nbus_stop", "konkuk",    Mode::WALK, 0,     10, 0.8);

    // 따릉이 (단방향)
    graph.addEdge("bike_1",    "nbus_stop", Mode::BIKE, 1000,  8,  1.2);

    // 심야버스 (단방향)
    graph.addEdge("nbus_stop", "sinchon",   Mode::BUS,  1500,  40, 12.0);

    // 택시 (단방향)
    graph.addEdge("sinchon",   "ilsan",     Mode::TAXI, 18000, 30, 22.0);
    graph.addEdge("konkuk",    "ilsan",     Mode::TAXI, 35000, 50, 40.0);

    std::cout << "=== TransportGraph 검증 테스트 ===\n\n";

    check("노드 수 6개", graph.nodeCount() == 6);
    check("엣지 수 8개", graph.edgeCount() == 8);

    const Node* konkuk = graph.getNode("konkuk");
    check("기존 노드 조회", konkuk != nullptr);
    check("노드 정보 유지", konkuk && konkuk->name == "건대입구역");
    check("없는 노드는 nullptr", graph.getNode("missing") == nullptr);

    check("건대입구 출발 엣지 3개", graph.getEdges("konkuk").size() == 3);
    check("엣지가 없는 노드는 빈 목록", graph.getEdges("guui").empty());
    check("없는 노드의 엣지는 빈 목록", graph.getEdges("missing").empty());

    check("기존 도보 엣지 탐지",
          graph.hasEdge("konkuk", "bike_1", Mode::WALK));
    check("이동수단이 다른 엣지는 없음",
          !graph.hasEdge("konkuk", "bike_1", Mode::BIKE));
    check("없는 방향의 엣지는 없음",
          !graph.hasEdge("nbus_stop", "bike_1", Mode::BIKE));

    const int edgeCountBeforeInvalidAdds = graph.edgeCount();
    graph.addEdge("missing", "konkuk", Mode::WALK, 0, 1, 0.1);
    graph.addEdge("konkuk", "missing", Mode::WALK, 0, 1, 0.1);
    check("없는 출발/도착 노드의 엣지 추가 거부",
          graph.edgeCount() == edgeCountBeforeInvalidAdds);

    check("도보 문자열 변환", modeToString(Mode::WALK) == "도보");
    check("버스 문자열 변환", modeToString(Mode::BUS) == "버스");
    check("택시 문자열 변환", modeToString(Mode::TAXI) == "택시");
    check("따릉이 문자열 변환", modeToString(Mode::BIKE) == "따릉이");
    check("알 수 없는 이동수단 문자열 변환",
          modeToString(static_cast<Mode>(-1)) == "알 수 없음");

    std::cout << "\n=== 테스트 완료: 실패 " << failedTests << "개 ===\n";
    return failedTests == 0 ? 0 : 1;
}
