#include "../src/astar.h"
#include "../src/search_core.h"
#include <iostream>
#include <memory>
#include <random>

int main() {
    int checks=0,failures=0;
    auto check=[&](const std::string& label,bool ok) { ++checks; if (!ok) ++failures;
        if (!ok) std::cout << "FAIL " << label << '\n'; };
    // Independent full scan proves the maintained bound equals the original formula.
    auto scan=[](const TransportGraph& graph) {
        double rate=std::numeric_limits<double>::infinity();
        for (const auto& from : graph.getAllNodes()) for (const auto& edge : graph.getEdges(from.id)) {
            const auto to=graph.getNode(edge.to);
            const auto distance=nightway::geoDistance(from.lat,from.lng,to->lat,to->lng);
            if (distance>0) rate=std::min(rate,edge.time/distance);
        }
        return std::isfinite(rate)?rate:0;
    };
    auto valid=[&](const TransportGraph& graph) {
        return std::abs(scan(graph)-graph.timeLowerBoundMinutesPerKm())<1e-12;
    };
    TransportGraph graph;
    check("empty graph has zero lower bound",graph.timeLowerBoundMinutesPerKm()==0);
    graph.addNode("s","s",0,0); graph.addNode("m","m",0,90); graph.addNode("g","g",0,1);
    graph.addEdge("s","g",Mode::TAXI,0,10,1);
    check("first edge creates valid bound",valid(graph) && graph.timeLowerBoundMinutesPerKm()>0);
    graph.addEdge("s","m",Mode::BUS,0,1,1);
    graph.addEdge("m","g",Mode::BUS,0,1,1);
    check("fast edges lower bound immediately",valid(graph));
    std::unique_ptr<PathResult> result(astar(graph,"s","g",0,0,"time"));
    check("fast edge exactness preserved",result && result->totalTime==2);
    auto copy=graph;
    graph.addEdge("s","g",Mode::TAXI,0,0,1);
    check("zero-minute edge disables bound",valid(graph) && graph.timeLowerBoundMinutesPerKm()==0);
    check("copy has independent bound",valid(copy) && copy.timeLowerBoundMinutesPerKm()>0);
    copy.addNode("m","m",0,.5);
    check("moving existing node rebuilds and raises obsolete minimum",valid(copy)
          && copy.timeLowerBoundMinutesPerKm()>graph.timeLowerBoundMinutesPerKm());
    copy.addNode("s","renamed",0,0);
    check("rename does not invalidate cached formula",valid(copy));
    TransportGraph same;
    same.addNode("a","a",37,127); same.addNode("b","b",37,127);
    same.addEdge("a","b",Mode::BUS,0,3,100);
    check("same-coordinate edges impose no geographic bound",valid(same) && same.timeLowerBoundMinutesPerKm()==0);
    same.addNode("b","b",37.01,127);
    check("moving endpoint from coincident position rebuilds bound",valid(same) && same.timeLowerBoundMinutesPerKm()>0);
    same.addNode("b","b",37,127);
    check("moving endpoint to coincident position clears obsolete bound",valid(same) && same.timeLowerBoundMinutesPerKm()==0);
    same=copy;
    check("assignment carries correct bound",valid(same));
    const auto before=same.timeLowerBoundMinutesPerKm();
    try { same.addEdge("s","g",Mode::TAXI,0,-1,0); } catch (const std::invalid_argument&) {}
    check("rejected mutation preserves bound",same.timeLowerBoundMinutesPerKm()==before && valid(same));
    // Seeded random insertions, coordinate replacements and graph copies.
    std::mt19937 random(20261008);
    TransportGraph generated;
    for (int i=0;i<20;++i) generated.addNode(std::to_string(i),"node",37+i*.001,127+i*.001);
    for (int i=0;i<200;++i) {
        const auto from=std::to_string(random()%20),to=std::to_string(random()%20);
        generated.addEdge(from,to,Mode::TAXI,random()%20,1+random()%20,0);
        check("random insertion matches scan "+std::to_string(i),valid(generated));
        if (i%5==0) {
            generated.addNode(from,"moved",37+(random()%100)*.001,127+(random()%100)*.001);
            check("random coordinate replacement matches scan "+std::to_string(i),valid(generated));
        }
        auto snapshot=generated;
        check("random copy matches scan "+std::to_string(i),valid(snapshot));
    }
    std::cout << "Checks: " << checks << ", failures: " << failures << '\n';
    return failures?1:0;
}
