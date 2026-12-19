#include "../src/alt.h"
#include "../src/benchmark.h"
#include <iostream>
#include <random>

int main() {
    int checks=0, failures=0;
    auto check=[&](const std::string& label,bool ok) {
        ++checks; if (!ok) { ++failures; std::cout << "FAIL " << label << '\n'; }
    };
    auto rejects=[&](auto operation) {
        try { operation(); } catch (const std::invalid_argument&) { return true; }
        return false;
    };
    TransportGraph empty;
    nightway::LandmarkIndex emptyIndex(empty);
    check("empty index",emptyIndex.matches(empty) && emptyIndex.landmarkIds().empty()
          && emptyIndex.lowerBound("missing","missing")==0);
    TransportGraph graph;
    for (const auto& id : {"s","v","t","l","isolated"}) graph.addNode(id,id,37,127);
    graph.addEdge("l","s",Mode::TAXI,0,3,0);
    graph.addEdge("s","v",Mode::TAXI,5,2,0);
    graph.addEdge("v","t",Mode::TAXI,5,4,0);
    graph.addEdge("t","l",Mode::TAXI,0,1,0);
    graph.addEdge("s","t",Mode::TAXI,20,10,0);
    nightway::LandmarkIndex index(graph,1,{"l"});
    check("directed landmark bounds are not symmetric",index.lowerBound("s","t")==6 && index.lowerBound("t","s")==0);
    check("infinities never subtracted",index.lowerBound("isolated","t")==0 && index.lowerBound("t","isolated")==0);
    check("index size",index.distanceTableBytes()==5*2*sizeof(long long) && index.preparationUs()>=0);
    check("known time answer",nightway::altSearch(graph,index,"s","t",10,0).paths.front().totalTime==6);
    check("budget rules retained",nightway::altSearch(graph,index,"s","t",9,0).paths.empty());
    check("same node empty trip",nightway::altSearch(graph,index,"s","s",0,0).paths.front().steps.empty());
    check("invalid landmark rejected",rejects([&] { nightway::LandmarkIndex invalid(graph,1,{"missing"}); }));
    check("duplicate landmark rejected",rejects([&] { nightway::LandmarkIndex invalid(graph,1,{"s","s"}); }));
    check("cost ALT forbidden",rejects([&] { nightway::searchPaths(graph,"s","t",20,0,"cost",true,false,100,&index); }));
    auto copy=graph;
    check("unchanged copy reuses index",index.matches(copy));
    graph.addEdge("s","t",Mode::TAXI,0,0,0);
    check("mutation invalidates only changed copy",!index.matches(graph) && index.matches(copy));
    check("stale index search rejected",rejects([&] { nightway::altSearch(graph,index,"s","t",20,0); }));
    nightway::LandmarkIndex rebuilt(graph);
    check("rebuild sees faster new edge",nightway::altSearch(graph,rebuilt,"s","t",0,0).paths.front().totalTime==0);
    graph=copy;
    check("restoring same structural snapshot is compatible",index.matches(graph));
    TransportGraph unrelated;
    unrelated.addNode("s","s",37,127); unrelated.addNode("t","t",37,127);
    unrelated.addEdge("s","t",Mode::TAXI,0,1,0);
    graph=unrelated;
    check("assignment cannot reuse obsolete index",!index.matches(graph));
    nightway::LandmarkIndex beforeMove(copy);
    auto moved=std::move(copy);
    check("move destination can reuse identical snapshot",beforeMove.matches(moved));
    check("moved-from graph rejected",!beforeMove.matches(copy));
    nightway::LandmarkIndex beforeRename(moved);
    moved.addNode("s","renamed",37,127);
    check("node replacement invalidates index",!beforeRename.matches(moved));
    nightway::LandmarkIndex beforeRejected(moved);
    check("invalid edge rejected",rejects([&] { moved.addEdge("s","t",Mode::TAXI,0,-1,0); }));
    check("rejected validation preserves snapshot",beforeRejected.matches(moved));
    nightway::LandmarkIndex zeroLandmarks(moved,0);
    check("zero landmarks is safe zero bound",zeroLandmarks.lowerBound("s","t")==0);
    nightway::LandmarkIndex deterministic(moved,99), again(moved,99);
    check("selection deterministic and capped",deterministic.landmarkIds()==again.landmarkIds()
          && deterministic.landmarkIds().size()==static_cast<std::size_t>(moved.nodeCount()));

    // Independent Floyd-Warshall oracle: asymmetric, disconnected, zero-time,
    // parallel and same-coordinate edges. No dependence on the search engine.
    std::mt19937 random(20261009);
    constexpr int n=8; constexpr long long inf=1000000000000LL;
    for (int sample=0; sample<16; ++sample) {
        TransportGraph generated;
        std::vector<std::vector<long long>> distance(n,std::vector<long long>(n,inf));
        for (int i=0;i<n;++i) {
            generated.addNode(std::to_string(i),"node",37+(sample%2 ? i*.01 : 0),127);
            distance[i][i]=0;
        }
        for (int i=0;i<20;++i) {
            const int a=random()%n,b=random()%n,time=random()%16;
            generated.addEdge(std::to_string(a),std::to_string(b),Mode::TAXI,random()%12,time,0);
            distance[a][b]=std::min(distance[a][b],static_cast<long long>(time));
        }
        for (int k=0;k<n;++k) for (int a=0;a<n;++a) for (int b=0;b<n;++b)
            distance[a][b]=std::min(distance[a][b],distance[a][k]+distance[k][b]);
        nightway::LandmarkIndex landmarks(generated,sample%5);
        for (int a=0;a<n;++a) for (int b=0;b<n;++b) {
            const auto start=std::to_string(a),end=std::to_string(b);
            const auto bound=landmarks.lowerBound(start,end);
            check("Floyd lower bound",bound>=0 && bound<=distance[a][b] && (a!=b || bound==0));
            const auto result=nightway::altSearch(generated,landmarks,start,end,10000,10000);
            check("Floyd shortest time",distance[a][b]==inf ? result.paths.empty()
                  : !result.paths.empty() && result.paths.front().totalTime==distance[a][b]);
            const auto limited=nightway::altSearch(generated,landmarks,start,end,12,0);
            const auto dijkstra=nightway::searchPaths(generated,start,end,12,0,"time",false);
            check("constrained results match Dijkstra",nightway::benchmark::metrics(limited)==nightway::benchmark::metrics(dijkstra));
        }
    }
    // Landmark relaxation must not erase stateful boarding/rental constraints.
    TransportGraph mobility;
    mobility.addNode("s","s",37,127); mobility.addNode("t","t",37,127);
    mobility.addBikeStation("a","a",37,127,1); mobility.addBikeStation("b","b",37,127,0);
    mobility.addEdge("s","a",Mode::BUS,2150,2,0,"N1");
    mobility.addEdge("a","b",Mode::BUS,2150,2,0,"N1");
    mobility.addEdge("b","t",Mode::BUS,2150,2,0,"N2");
    mobility.addEdge("a","a",Mode::BIKE,1000,1,0,"",BikeAction::RENT);
    mobility.addEdge("a","b",Mode::BIKE,0,1,0,"",BikeAction::RIDE);
    mobility.addEdge("b","b",Mode::BIKE,0,1,0,"",BikeAction::RETURN);
    mobility.addEdge("b","t",Mode::WALK,0,4,0);
    nightway::LandmarkIndex stateIndex(mobility,2);
    for (int budget : {0,2149,2150,3150,4300,10000}) for (int walk : {0,3,4}) {
        const auto result=nightway::altSearch(mobility,stateIndex,"s","t",budget,walk);
        const auto reference=nightway::searchPaths(mobility,"s","t",budget,walk,"time",false);
        check("bike and bus resource states",nightway::benchmark::metrics(result)==nightway::benchmark::metrics(reference));
    }
    std::cout << "Checks: " << checks << ", failures: " << failures << '\n';
    return failures ? 1 : 0;
}
