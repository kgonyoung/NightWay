#include "../src/loader.h"
#include "../src/taxi.h"
#include <nlohmann/json.hpp>
#include <chrono>
#include <cmath>
#include <filesystem>
#include <fstream>
#include <iostream>

using json=nlohmann::json;

int main() {
    int checks=0, failures=0;
    auto check=[&](const std::string& label,bool ok) {
        ++checks; if (!ok) ++failures;
        std::cout << (ok ? "PASS " : "FAIL ") << label << '\n';
    };
    const auto directory=std::filesystem::temp_directory_path()/
        ("nightway-routing-"+std::to_string(std::chrono::steady_clock::now().time_since_epoch().count()));
    std::filesystem::create_directory(directory);
    struct Cleanup { std::filesystem::path path; ~Cleanup(){ std::error_code e; std::filesystem::remove_all(path,e); } } cleanup{directory};
    const auto file=directory/"routes.json";

    auto cache=[] {
        return json{
            {"schemaVersion",1},{"provider","osrm"},{"generatedAt","2026-10-24T07:00:00+00:00"},
            {"edges",json::array({{
                {"from","a"},{"to","b"},{"mode","taxi"},{"profile","driving"},
                {"fromLat",37.0},{"fromLng",127.0},{"toLat",37.01},{"toLng",127.01},
                {"distanceMeters",2500.0},{"durationSeconds",420.0},
                {"geometry",json::array({json::array({127.0,37.0}),json::array({127.005,37.006}),json::array({127.01,37.01})})}
            }})}
        };
    };
    TransportGraph graph;
    graph.addNode("a","A",37.0,127.0);
    graph.addNode("b","B",37.01,127.01);
    graph.addEdge("a","b",Mode::TAXI,10000,30,10.0);
    std::ofstream(file) << cache().dump();
    loadRoutedEdgeMetrics(graph,file.string());
    const auto& edge=graph.getEdges("a").front();
    check("distance replaced",std::abs(edge.distance-2.5)<1e-12);
    check("duration rounded up",edge.time==7);
    check("taxi fare recalculated",edge.cost==calcTaxiFare(2.5));
    check("geometry and source retained",edge.geometry.size()==3 && edge.routingSource=="osrm:driving");
    check("routing metadata",graph.getRoutingDataInfo().routedEdges==1
          && graph.getRoutingDataInfo().taxiEdges==1);

    auto invalid=cache(); invalid["edges"][0]["fromLat"]=38.0;
    std::ofstream(file) << invalid.dump();
    bool rejected=false;
    try { loadRoutedEdgeMetrics(graph,file.string()); }
    catch (const std::exception&) { rejected=true; }
    check("stale coordinates rejected",rejected);
    check("rejected cache preserves graph",std::abs(graph.getEdges("a").front().distance-2.5)<1e-12);

    TransportGraph strictGraph;
    strictGraph.addNode("a","A",37.0,127.0);
    strictGraph.addNode("b","B",37.01,127.01);
    strictGraph.addNode("c","C",37.02,127.02);
    strictGraph.addEdge("a","b",Mode::TAXI,10000,30,10.0);
    strictGraph.addEdge("a","c",Mode::TAXI,12000,35,12.0);
    strictGraph.addEdge("a","c",Mode::WALK,0,40,3.0);
    std::ofstream(file) << cache().dump();
    loadRoutedEdgeMetrics(strictGraph,file.string(),true);
    check("strict removes unrouted covered-mode edge",
          !strictGraph.hasEdge("a","c",Mode::TAXI));
    check("strict retains mode without cache coverage",
          strictGraph.hasEdge("a","c",Mode::WALK));
    check("strict metadata records pruning",
          strictGraph.getRoutingDataInfo().strictRoadCoverage
          && strictGraph.getRoutingDataInfo().prunedFallbackEdges==1);
    std::cout << "Checks: " << checks << ", failures: " << failures << '\n';
    return failures ? 1 : 0;
}
