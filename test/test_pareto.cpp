#include "../src/pareto.h"
#include "../src/astar.h"
#include "../src/alt.h"
#include <iostream>
#include <memory>
#include <random>
#include <set>
#include <functional>
using Metrics = std::pair<int, int>;
int checks = 0, failures = 0;
void check(const std::string& text, bool ok) {
    ++checks;
    if (!ok) { ++failures; std::cout << "FAIL " << text << '\n'; }
}
std::set<Metrics> frontier(const std::set<Metrics>& all) {
    std::set<Metrics> result;
    for (auto value : all) {
        bool dominated = false;
        for (auto other : all)
            if (other != value && other.first <= value.first && other.second <= value.second) dominated = true;
        if (!dominated) result.insert(value);
    }
    return result;
}
std::set<Metrics> metrics(const nightway::SearchResults& results) {
    std::set<Metrics> answer;
    for (const auto& path : results.paths) answer.emplace(path.totalCost, path.totalTime);
    return answer;
}
int main() {
    TransportGraph g;
    g.addNode("s", "s", 37, 127); g.addNode("g", "g", 37, 127);
    for (const auto& value : {Metrics{100,30}, {200,20}, {300,10}, {200,40}, {300,10}})
        g.addEdge("s", "g", Mode::TAXI, value.first, value.second, 0);
    auto result = paretoSearch(g, "s", "g", 300, 0);
    check("three tradeoffs, no dominated/duplicate pairs", result.complete && metrics(result) == std::set<Metrics>{{100,30},{200,20},{300,10}});
    check("sorted by cost", result.paths.size() == 3 && result.paths[0].totalCost == 100 && result.paths[2].totalCost == 300);
    result = paretoSearch(g, "s", "g", 199, 0);
    check("budget removes costly tradeoffs", metrics(result) == std::set<Metrics>{{100,30}});
    result = paretoSearch(g, "s", "s", 0, 0);
    check("start=end singleton", result.complete && result.paths.size() == 1 && result.paths[0].steps.empty());
    result = paretoSearch(g, "s", "g", 300, 0, 1);
    check("label limit reported incomplete", !result.complete && result.generatedLabels == 1);
    result = paretoSearch(g, "s", "g", 300, 0, 0);
    check("zero label limit reported incomplete", !result.complete && result.paths.empty());
    g.addEdge("s", "s", Mode::WALK, 0, 0, 0);
    result = paretoSearch(g, "s", "g", 300, 0);
    check("zero resource cycle terminates", result.complete && result.paths.size() == 3);

    // Independent exhaustive oracle on small DAGs. Fare formula is deliberately
    // repeated here, rather than calling production transition/frontier helpers.
    std::mt19937 random(20261008);
    for (int trial = 0; trial < 120; ++trial) {
        TransportGraph dag;
        for (int i = 0; i < 7; ++i) dag.addNode(std::to_string(i), "node", i*7, i*11);
        for (int i = 0; i < 6; ++i) for (int j = i+1; j < 7; ++j) {
            if (random()%3 == 0) continue;
            const Mode mode = static_cast<Mode>(random()%4);
            const int cost = mode == Mode::WALK ? 0 : static_cast<int>(random()%8);
            const std::string route = mode == Mode::BUS ? (random()%2 ? "A" : "B") : "";
            dag.addEdge(std::to_string(i), std::to_string(j), mode, cost, random()%9, 1, route);
        }
        const int budget = random()%20, walkLimit = random()%15;
        std::set<Metrics> feasible;
        std::function<void(const std::string&,int,int,int,const std::string&)> enumerate;
        enumerate = [&](const std::string& node, int cost, int time, int walk, const std::string& service) {
            if (node == "6") { feasible.emplace(cost, time); return; }
            for (const auto& edge : dag.getEdges(node)) {
                const int fee = edge.mode == Mode::BUS && !edge.routeId.empty() && edge.routeId == service ? 0 : edge.cost;
                const int newWalk = walk + (edge.mode == Mode::WALK ? edge.time : 0);
                if (cost+fee <= budget && newWalk <= walkLimit)
                    enumerate(edge.to, cost+fee, time+edge.time, newWalk, edge.mode == Mode::BUS ? edge.routeId : "");
            }
        };
        enumerate("0", 0, 0, 0, "");
        result = paretoSearch(dag, "0", "6", budget, walkLimit);
        check("oracle complete " + std::to_string(trial), result.complete);
        check("oracle exact frontier " + std::to_string(trial), metrics(result) == frontier(feasible));
        const nightway::LandmarkIndex landmarks(dag,4);
        const auto alt=nightway::altSearch(dag,landmarks,"0","6",budget,walkLimit);
        std::set<Metrics> expectedTime;
        if (!feasible.empty()) expectedTime.insert(*std::min_element(feasible.begin(),feasible.end(),
            [](const Metrics& a,const Metrics& b) { return a.second!=b.second ? a.second<b.second : a.first<b.first; }));
        check("ALT independent fare/walk oracle " + std::to_string(trial),metrics(alt)==expectedTime);
        for (auto search : {dijkstra, astar}) for (const auto& objective : {"cost", "time"}) {
            std::unique_ptr<PathResult> path(search(dag, "0", "6", budget, walkLimit, objective));
            bool ok = feasible.empty() ? !path : static_cast<bool>(path);
            if (ok && path) {
                int minimum = std::numeric_limits<int>::max();
                for (auto pair : feasible) minimum = std::min(minimum, std::string(objective) == "cost" ? pair.first : pair.second);
                ok = minimum == (std::string(objective) == "cost" ? path->totalCost : path->totalTime)
                    && feasible.count({path->totalCost, path->totalTime});
            }
            check("oracle objective " + std::to_string(trial), ok);
        }
    }
    std::cout << "Checks: " << checks << ", failures: " << failures << '\n';
    return failures ? 1 : 0;
}
