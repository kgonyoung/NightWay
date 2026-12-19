#include "../src/benchmark.h"
#include <iostream>

int main() {
    int checks=0,failures=0;
    auto check=[&](const std::string& label,bool ok) { ++checks; if (!ok) ++failures;
        std::cout << (ok ? "PASS " : "FAIL ") << label << '\n'; };
    auto rejected=[](auto operation) { try {operation();} catch(const std::runtime_error&) {return true;} return false; };
    TransportGraph graph;
    graph.addNode("s","s",37,127); graph.addNode("g","g",37.01,127.01);
    graph.addEdge("s","g",Mode::TAXI,100,10,1);
    graph.addEdge("s","g",Mode::TAXI,200,5,1);
    auto cost=nightway::searchPaths(graph,"s","g",200,0,"cost",false);
    auto time=nightway::searchPaths(graph,"s","g",200,0,"time",false);
    auto aCost=nightway::searchPaths(graph,"s","g",200,0,"cost",true);
    auto aTime=nightway::searchPaths(graph,"s","g",200,0,"time",true);
    auto frontier=paretoSearch(graph,"s","g",200,0);
    nightway::benchmark::verify(cost,time,aCost,aTime,frontier);
    check("objective outcomes verified against frontier",frontier.paths.size()==2);
    check("non-time A* does not prepare geometric bound",cost.heuristicSetupUs==0 && time.heuristicSetupUs==0 && aCost.heuristicSetupUs==0);
    check("preparation timer included in engine timer",aTime.heuristicSetupUs<=aTime.elapsedUs);
    auto partial=frontier; partial.complete=false;
    check("partial Pareto cannot pass exact comparison",rejected([&]{ nightway::benchmark::verify(cost,time,aCost,aTime,partial); }));
    auto wrong=aTime; wrong.paths[0].totalCost=999;
    check("wrong objective cannot pass comparison",rejected([&]{ nightway::benchmark::verify(cost,time,aCost,wrong,frontier); }));
    auto duplicate=frontier; duplicate.paths.push_back(duplicate.paths[0]);
    check("duplicate frontier rejected",rejected([&]{ nightway::benchmark::verify(cost,time,aCost,aTime,duplicate); }));
    auto dominated=frontier; auto path=dominated.paths[0]; path.totalCost=300; path.totalTime=10; dominated.paths.push_back(path);
    check("dominated frontier rejected",rejected([&]{ nightway::benchmark::verify(cost,time,aCost,aTime,dominated); }));
    for (auto value : {cost.paths[0],time.paths[0]}) nightway::benchmark::verifyPath(value,"s","g",200,0);
    check("valid path totals accepted",true);
    auto bad=cost.paths[0]; bad.totalTime++;
    check("wrong total rejected",rejected([&]{ nightway::benchmark::verifyPath(bad,"s","g",200,0); }));
    bad=cost.paths[0]; bad.steps[0].fromId="g";
    check("disconnected path rejected",rejected([&]{ nightway::benchmark::verifyPath(bad,"s","g",200,0); }));
    check("budget violation rejected",rejected([&]{ nightway::benchmark::verifyPath(cost.paths[0],"s","g",99,0); }));
    bad=cost.paths[0]; bad.steps[0].mode=Mode::WALK;
    check("walk violation rejected",rejected([&]{ nightway::benchmark::verifyPath(bad,"s","g",200,9); }));
    bad=cost.paths[0]; bad.totalDistance=std::numeric_limits<double>::quiet_NaN();
    check("non-finite distance rejected",rejected([&]{ nightway::benchmark::verifyPath(bad,"s","g",200,0); }));
    nightway::SearchResults empty;
    nightway::benchmark::verify(empty,empty,empty,empty,empty);
    check("unreachable results agree",true);
    std::cout << "Checks: " << checks << ", failures: " << failures << '\n';
    return failures ? 1 : 0;
}
