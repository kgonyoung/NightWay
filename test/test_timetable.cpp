#include "../src/alt.h"
#include "../src/pareto.h"
#include "../src/timetable_loader.h"
#include "../src/benchmark.h"
#include <functional>
#include <iostream>
#include <random>
#include <set>

int main() {
    int checks=0,failures=0;
    auto check=[&](const std::string& label,bool ok) {
        ++checks; if (!ok) { ++failures; std::cout << "FAIL " << label << '\n'; }
    };
    auto rejects=[](auto operation) { try { operation(); } catch (const std::exception&) { return true; } return false; };
    check("night boundary and midnight",nightway::nightDepartureMinute("18:00")==1080
        && nightway::nightDepartureMinute("23:59")==1439 && nightway::nightDepartureMinute("00:00")==1440
        && nightway::nightDepartureMinute("17:59")==2519);
    check("extended service clocks",nightway::parseClockMinutes("24:01")==1441
        && nightway::serviceClock(1441)=="+1일 00:01" && nightway::serviceClock(2880)=="+2일 00:00");
    for (const std::string bad : {"24:00","-1:00","9:00","01:60","00:0x"," 00:00","00:00x","99:00"})
        check("invalid departure "+bad,rejects([&] { nightway::nightDepartureMinute(bad); }));
    TransportGraph graph;
    for (const auto& id : {"s","m","g","isolated"}) graph.addNode(id,id,37,127);
    graph.addEdge("s","m",Mode::BUS,100,3,0,"N"); graph.addEdge("m","g",Mode::BUS,100,4,0,"N");
    const std::vector<nightway::ServicePlan> plans={{"N",10,30,10}};
    const nightway::BusTimetable timetable(graph,plans);
    check("stop offsets follow directed ride durations",timetable.schedules().at("N").stops[1].offsetMinutes==3
          && timetable.schedules().at("N").stops[2].offsetMinutes==7);
    for (const auto& [arrive,expected] : {std::pair{0,10},std::pair{10,0},std::pair{11,9},std::pair{30,0}})
        check("departure boundary waiting",timetable.waitingMinutes("N","s",arrive)==expected);
    check("last bus missed",!timetable.waitingMinutes("N","s",31));
    check("intermediate stop uses offset",timetable.waitingMinutes("N","m",30)==3);
    check("no fabricated missing service",!timetable.waitingMinutes("missing","s",0)
          && !timetable.waitingMinutes("N","missing",0));
    nightway::SearchTiming timing{&timetable,0};
    auto result=nightway::searchPaths(graph,"s","g",100,0,"time",false,false,1000,nullptr,&timing);
    check("wait once per boarding",result.paths.size()==1 && result.paths[0].totalCost==100
        && result.paths[0].totalTime==17 && result.paths[0].steps[0].waitTime==10 && result.paths[0].steps[1].waitTime==0);
    timing.departureServiceMinute=30;
    result=nightway::searchPaths(graph,"s","g",100,0,"time",true,false,1000,nullptr,&timing);
    check("onboard last trip can continue after origin last departure",result.paths.size()==1 && result.paths[0].totalTime==7);
    timing.departureServiceMinute=31;
    check("missed origin last trip cannot board",nightway::searchPaths(graph,"s","g",100,0,"time",false,false,1000,nullptr,&timing).paths.empty());
    check("intermediate last trip remains boardable",nightway::searchPaths(graph,"m","g",100,0,"time",false,false,1000,nullptr,&timing).paths.front().totalTime==6);
    auto changed=graph; changed.addEdge("s","g",Mode::WALK,0,1,0);
    check("stale timetable rejected",rejects([&] { nightway::searchPaths(changed,"s","g",100,10,"time",false,false,1000,nullptr,&timing); }));
    check("unchanged copy retains timetable validity",timetable.matches(graph));
    const nightway::LandmarkIndex index(graph);
    for (int departure=0;departure<=40;++departure) {
        timing.departureServiceMinute=departure;
        auto d=nightway::searchPaths(graph,"s","g",100,0,"time",false,false,1000,nullptr,&timing);
        auto a=nightway::altSearch(graph,index,"s","g",100,0,&timing);
        check("ALT bound safe with waiting",nightway::benchmark::metrics(d)==nightway::benchmark::metrics(a));
    }
    for (const auto& bad : std::vector<std::vector<nightway::ServicePlan>>{
        {},{{"N",-1,30,10}},{{"N",10,9,10}},{{"N",10,30,0}},{{"N",10,31,10}},
        {{"N",10,30,1441}},{{"N",10,3000,10}},{{"unknown",10,30,10}},{{"N",10,30,10},{"N",10,30,10}}})
        check("invalid service plan rejected",rejects([&] { nightway::BusTimetable invalid(graph,bad); }));
    for (int variant=0;variant<4;++variant) {
        auto invalid=graph;
        if (variant==0) invalid.addEdge("s","g",Mode::BUS,100,1,0,"N");
        if (variant==1) invalid.addEdge("g","s",Mode::BUS,100,1,0,"N");
        if (variant==2) invalid.addEdge("isolated","g",Mode::BUS,100,1,0,"N");
        if (variant==3) invalid.addEdge("g","s",Mode::BUS,100,1,0);
        check("ambiguous/unknown route cannot use implicit schedule",rejects([&] { nightway::BusTimetable bad(invalid,plans); }));
    }
    nlohmann::json config={{"schemaVersion",1},{"synthetic",true},{"source","unit_test"},{"serviceDayStartHour",18},
        {"services", {{{"routeId","N"},{"firstDeparture","00:10"},{"lastDeparture","00:30"},{"headwayMinutes",10}}}}};
    check("valid explicit synthetic loader",nightway::parseDemoTimetable(graph,config).source()=="unit_test");
    for (const auto& [field,value] : std::vector<std::pair<std::string,nlohmann::json>>{
        {"synthetic",false},{"synthetic",1},{"schemaVersion",true},{"schemaVersion",1.0},
        {"serviceDayStartHour",18.0},{"serviceDayStartHour",0},{"source",""},{"services",nlohmann::json::object()}}) {
        auto bad=config; bad[field]=value;
        check("invalid timetable JSON metadata",rejects([&] { nightway::parseDemoTimetable(graph,bad); }));
    }
    auto bad=config; bad["services"][0]["headwayMinutes"]=true;
    check("boolean headway rejected",rejects([&] { nightway::parseDemoTimetable(graph,bad); }));

    // Independent exhaustive DAG oracle: enumerates literal departures, not the
    // production ceil formula, transitionFare or dominance implementation.
    std::mt19937 random(20261010);
    using Pair=std::pair<int,int>;
    for (int trial=0;trial<60;++trial) {
        TransportGraph dag; std::vector<nightway::ServicePlan> schedule;
        std::map<std::string,nightway::ServicePlan> byRoute;
        for (int i=0;i<6;++i) dag.addNode(std::to_string(i),"node",37+i*.001,127);
        for (int i=0;i<5;++i) for (int j=i+1;j<6;++j) {
            if (random()%3==0) continue;
            const Mode mode=static_cast<Mode>(random()%3);
            const std::string route=mode==Mode::BUS ? "R"+std::to_string(i)+"_"+std::to_string(j) : "";
            dag.addEdge(std::to_string(i),std::to_string(j),mode,mode==Mode::WALK ? 0 : random()%7,random()%6,0,route);
            if (!route.empty()) { nightway::ServicePlan p{route,static_cast<int>(random()%6),30,5};
                p.lastDeparture=p.firstDeparture+25; schedule.push_back(p); byRoute.emplace(route,p); }
        }
        const nightway::BusTimetable times(dag,schedule);
        const nightway::LandmarkIndex bounds(dag,3);
        const int budget=random()%15,walkLimit=random()%10;
        for (int departure : {0,7,17,32}) {
            std::set<Pair> feasible;
            std::function<void(std::string,int,int,int,std::string)> enumerate;
            enumerate=[&](std::string node,int cost,int elapsed,int walk,std::string onboard) {
                if (node=="5") { feasible.emplace(cost,elapsed); return; }
                for (const auto& edge : dag.getEdges(node)) {
                    int wait=0;
                    if (edge.mode==Mode::BUS && edge.routeId!=onboard) {
                        bool found=false; const auto& plan=byRoute.at(edge.routeId);
                        for (int bus=plan.firstDeparture;bus<=plan.lastDeparture;bus+=plan.headwayMinutes)
                            if (bus>=departure+elapsed) { wait=bus-departure-elapsed; found=true; break; }
                        if (!found) continue;
                    }
                    const int charge=edge.mode==Mode::BUS && edge.routeId==onboard ? 0 : edge.cost;
                    const int nextWalk=walk+(edge.mode==Mode::WALK ? edge.time : 0);
                    if (cost+charge<=budget && nextWalk<=walkLimit)
                        enumerate(edge.to,cost+charge,elapsed+wait+edge.time,nextWalk,edge.mode==Mode::BUS ? edge.routeId : "");
                }
            };
            enumerate("0",0,0,0,"");
            std::set<Pair> frontier;
            for (const auto& value : feasible) {
                bool dominated=false;
                for (const auto& other : feasible) if (other!=value && other.first<=value.first && other.second<=value.second) dominated=true;
                if (!dominated) frontier.insert(value);
            }
            nightway::SearchTiming query{&times,departure};
            const auto pareto=paretoSearch(dag,"0","5",budget,walkLimit,10000,&query);
            check("scheduled independent Pareto oracle",pareto.complete && nightway::benchmark::metrics(pareto)==frontier);
            for (bool h : {false,true}) for (const auto& objective : {"cost","time"}) {
                std::set<Pair> expected;
                if (!feasible.empty()) expected.insert(std::string(objective)=="cost" ? *feasible.begin()
                    : *std::min_element(feasible.begin(),feasible.end(),[](auto a,auto b) { return a.second!=b.second ? a.second<b.second : a.first<b.first; }));
                const auto found=nightway::searchPaths(dag,"0","5",budget,walkLimit,objective,h,false,10000,nullptr,&query);
                check("scheduled independent objective oracle",nightway::benchmark::metrics(found)==expected);
                if (std::string(objective)=="time" && h)
                    check("scheduled independent ALT oracle",nightway::benchmark::metrics(nightway::altSearch(dag,bounds,"0","5",budget,walkLimit,&query))==expected);
            }
        }
    }
    std::cout << "Checks: " << checks << ", failures: " << failures << '\n';
    return failures ? 1 : 0;
}
