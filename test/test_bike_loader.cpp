#include "../src/loader.h"
#include "../src/astar.h"
#include <iostream>
#include <memory>
int main(int argc, char** argv) {
    if (argc != 2) return 1;
    int failures = 0;
    int checks = 0;
    auto check = [&](const std::string& text, bool ok) {
        ++checks; if (!ok) ++failures;
        std::cout << (ok ? "PASS " : "FAIL ") << text << '\n';
    };
    TransportGraph g;
    g.addNode("base", "base", 37, 127);
    loadBikeStations(g, argv[1], std::vector<std::string>{"base"}, 1, 3);
    check("nearby stations include zero bikes", g.nodeCount() == 4 && g.getNode("c"));
    check("far station excluded", !g.getNode("far"));
    check("snapshot provenance and unknown return count", g.getBikeDataInfo().loadedStations == 3
          && g.getBikeDataInfo().unknownReturnStations == 1 && g.getBikeDataInfo().fetchedAt.empty());
    check("availability greater than racks remains valid", g.getNode("a")->availableBikes == 2);
    check("explicit return restriction", !g.getNode("b")->bikeReturnAllowed && g.getNode("b")->bikeReturnKnown);
    check("unknown return explicit assumption", g.getNode("c")->bikeReturnAllowed && !g.getNode("c")->bikeReturnKnown);
    check("rental, return, ride and bidirectional walk edges", g.edgeCount() == 18);
    check("station to bus base is walk, never direct bike return", g.hasEdge("a", "base", Mode::WALK) && !g.hasEdge("a", "base", Mode::BIKE));
    for (auto search : {dijkstra, astar}) {
        for (const auto& objective : {"cost", "time"}) {
            std::unique_ptr<PathResult> r(search(g, "a", "c", 1000, 0, objective));
            check("fixture rental/ride/return", r && r->totalCost == 1000 && r->totalTime == 4 && r->steps.size() == 3);
            r.reset(search(g, "a", "b", 1000, 0, objective));
            check("fixture blocked return", !r);
            r.reset(search(g, "c", "a", 1000, 0, objective));
            check("fixture empty rental rejected", !r);
        }
    }
    std::cout << "Checks: " << checks << ", failures: " << failures << '\n';
    return failures ? 1 : 0;
}
