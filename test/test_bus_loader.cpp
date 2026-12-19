#include <iostream>
#include <memory>
#include "../src/loader.h"
#include "../src/dijkstra.h"
#include "../src/astar.h"

int main(int argc, char** argv) {
    if (argc != 2) {
        std::cerr << "Usage: test_bus_loader <bus_boarding.json>\n";
        return 1;
    }
    int failures = 0;
    auto check = [&](const std::string& label, bool passed) {
        std::cout << (passed ? "PASS " : "FAIL ") << label << '\n';
        if (!passed) ++failures;
    };
    TransportGraph graph;
    const int fare = loadNightBus(graph, argv[1]);
    check("configured fare returned", fare == 2150);
    check("fixture nodes loaded", graph.nodeCount() == 3);
    check("fixture direction preserved", graph.edgeCount() == 2 && graph.getEdges("g").empty());
    const auto& busInfo = graph.getBusDataInfo();
    check("snapshot provenance retained", busInfo.sourceDate == "2026-11-30"
          && busInfo.loadedRoutes == 1 && busInfo.loadedStopOccurrences == 3
          && busInfo.snapshotFingerprint.size() == 16);
    const auto& edges = graph.getEdges("s");
    check("service id and boarding fare loaded", edges.size() == 1
          && edges[0].routeId == "TEST_N13" && edges[0].cost == 2150);
    for (const std::string objective : {"cost", "time"}) {
        std::unique_ptr<PathResult> d(dijkstra(graph, "s", "g", 2150, 0, objective));
        std::unique_ptr<PathResult> a(astar(graph, "s", "g", 2150, 0, objective));
        check(objective + " loader to Dijkstra fare", d && d->totalCost == 2150 && d->totalTime == 6);
        check(objective + " loader to A* fare", a && a->totalCost == 2150 && a->totalTime == 6);
        check(objective + " step charges sum to total", d && d->steps.size() == 2
              && d->steps[0].cost + d->steps[1].cost == d->totalCost
              && d->steps[0].busBoarding && !d->steps[1].busBoarding);
    }
    return failures == 0 ? 0 : 1;
}
