#pragma once
#include <memory>
#include <string>
#include <vector>
#include "../src/dijkstra.h"

// Shared behavior contract, exercised against both independent search engines.
template <typename Search, typename Check>
void checkBusFares(Search search, Check check) {
    auto graphWith = [](const std::vector<std::string>& ids) {
        TransportGraph graph;
        for (const auto& id : ids) graph.addNode(id, id, 37.0, 127.0);
        return graph;
    };
    for (const std::string objective : {"cost", "time"}) {
        const std::string prefix = "bus fare (" + objective + "): ";
        auto run = [&](const TransportGraph& graph, int budget, int maxWalk = 30) {
            return std::unique_ptr<PathResult>(search(graph, "s", "g", budget, maxWalk, objective));
        };

        auto continuous = graphWith({"s", "a", "b", "g"});
        continuous.addEdge("s", "a", Mode::BUS, 2150, 3, 1, "N13");
        continuous.addEdge("a", "b", Mode::BUS, 2150, 3, 1, "N13");
        continuous.addEdge("b", "g", Mode::BUS, 2150, 3, 1, "N13");
        auto path = run(continuous, 2150);
        check(prefix + "three stops within one fare budget", path && path->totalCost == 2150);
        check(prefix + "ride time preserved", path && path->totalTime == 9);
        check(prefix + "all ride segments preserved", path && path->steps.size() == 3);
        check(prefix + "first segment charged", path && path->steps[0].cost == 2150);
        check(prefix + "following segments free", path && path->steps.size() == 3
              && path->steps[1].cost == 0 && path->steps[2].cost == 0);
        check(prefix + "boarding and continuation metadata", path && path->steps.size() == 3
              && path->steps[0].routeId == "N13" && path->steps[0].busBoarding
              && path->steps[1].routeId == "N13" && !path->steps[1].busBoarding
              && !path->steps[2].busBoarding);
        check(prefix + "below boarding fare rejected", !run(continuous, 2149));

        auto change = graphWith({"s", "a", "g"});
        change.addEdge("s", "a", Mode::BUS, 2150, 3, 1, "N13");
        change.addEdge("a", "g", Mode::BUS, 2700, 3, 1, "N37");
        path = run(change, 4850);
        check(prefix + "route change charged new fare", path && path->totalCost == 4850);
        check(prefix + "route change recorded as boarding", path && path->steps.size() == 2
              && path->steps[1].routeId == "N37" && path->steps[1].busBoarding);
        check(prefix + "route change budget enforced", !run(change, 4849));

        for (const Mode mode : {Mode::WALK, Mode::BIKE, Mode::TAXI}) {
            auto reboard = graphWith({"s", "a", "b", "g"});
            reboard.addEdge("s", "a", Mode::BUS, 2150, 3, 1, "N13");
            reboard.addEdge("a", "b", mode, mode == Mode::WALK ? 0 : 1000, 2, 0.1);
            reboard.addEdge("b", "g", Mode::BUS, 2150, 3, 1, "N13");
            path = run(reboard, 5300);
            const int expected = 4300 + (mode == Mode::WALK ? 0 : 1000);
            check(prefix + "reboarding after " + modeToString(mode), path && path->totalCost == expected);
            check(prefix + "nonbus step ends ride " + modeToString(mode), path && path->steps.size() == 3
                  && path->steps[1].routeId.empty() && !path->steps[1].busBoarding
                  && path->steps[2].busBoarding);
            check(prefix + "reboarding budget after " + modeToString(mode), !run(reboard, expected - 1));
            if (mode == Mode::WALK)
                check(prefix + "walk limit still enforced", !run(reboard, expected, 1));
        }

        auto distinctStates = graphWith({"s", "a", "g"});
        distinctStates.addEdge("s", "a", Mode::BUS, 100, 1, 1, "A");
        distinctStates.addEdge("s", "a", Mode::BUS, 200, 2, 1, "B");
        distinctStates.addEdge("a", "g", Mode::BUS, 200, 1, 1, "B");
        path = run(distinctStates, 200);
        check(prefix + "dominated-looking onboard state kept", path && path->totalCost == 200);
        check(prefix + "correct onboard state time", path && path->totalTime == 3);

        auto equalStates = graphWith({"s", "a", "g"});
        equalStates.addEdge("s", "a", Mode::BUS, 200, 1, 1, "A");
        equalStates.addEdge("s", "a", Mode::BUS, 200, 1, 1, "B");
        equalStates.addEdge("a", "g", Mode::BUS, 200, 1, 1, "B");
        path = run(equalStates, 200);
        check(prefix + "equal labels on different services kept", path && path->totalCost == 200);

        auto legacy = graphWith({"s", "a", "g"});
        legacy.addEdge("s", "a", Mode::BUS, 100, 1, 1);
        legacy.addEdge("a", "g", Mode::BUS, 100, 1, 1);
        path = run(legacy, 200);
        check(prefix + "unidentified bus edges remain per-edge", path && path->totalCost == 200);
        check(prefix + "no invented free continuation", !run(legacy, 100));

        auto freeBus = graphWith({"s", "a", "g"});
        freeBus.addEdge("s", "a", Mode::BUS, 0, 1, 1, "FREE");
        freeBus.addEdge("a", "g", Mode::BUS, 0, 1, 1, "FREE");
        path = run(freeBus, 0);
        check(prefix + "zero fare service supported", path && path->totalCost == 0);
        check(prefix + "free service boarding still recorded", path && path->steps.size() == 2
              && path->steps[0].busBoarding && !path->steps[1].busBoarding);

        auto cycle = graphWith({"s", "a", "g"});
        cycle.addEdge("s", "a", Mode::BUS, 2150, 1, 1, "N13");
        cycle.addEdge("a", "s", Mode::BUS, 2150, 0, 0, "N13");
        cycle.addEdge("a", "g", Mode::BUS, 2150, 1, 1, "N13");
        path = run(cycle, 2150);
        check(prefix + "free ride cycle terminates", path && path->totalCost == 2150 && path->totalTime == 2);
    }
}
