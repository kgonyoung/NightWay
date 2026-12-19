#include "src/benchmark.h"
#include "src/data_validation.h"
#include "src/route_graph.h"
#include "src/alt.h"
#include <array>
#include <fstream>
#include <iostream>
#include <unordered_set>

using json=nlohmann::json;
namespace {
struct Method { const char* name; const char* objective; bool astar; bool pareto; };
constexpr std::array<Method,6> methods={{{"dijkstra_cost","cost",false,false},
    {"dijkstra_time","time",false,false},{"astar_cost","cost",true,false},
    {"astar_time","time",true,false},{"pareto","cost",false,true},{"alt_time","time",true,false}}};
int parseBounded(const std::string& value,int minimum,int maximum) {
    if (value.empty() || value.find_first_not_of("0123456789")!=std::string::npos)
        throw std::invalid_argument("Repeat/warmup count must be a decimal integer");
    const auto result=std::stoll(value);
    if (result<minimum || result>maximum) throw std::invalid_argument("Repeat/warmup count out of range");
    return static_cast<int>(result);
}
json signatures(const nightway::SearchResults& results) {
    json answer=json::array();
    for (const auto& path : results.paths) {
        json steps=json::array();
        for (const auto& step : path.steps)
            steps.push_back({step.fromId,step.toId,modeToString(step.mode),step.cost,step.time,
                             step.routeId,step.busBoarding,bikeActionToString(step.bikeAction)});
        answer.push_back({{"cost",path.totalCost},{"time",path.totalTime},{"steps",steps}});
    }
    return answer;
}
json compilerInfo() {
#if defined(_MSC_VER)
    json info={{"compiler","MSVC"},{"version",_MSC_VER},{"os","Windows"}};
#elif defined(__clang__)
    json info={{"compiler","Clang"},{"version",__clang_version__}};
#else
    json info={{"compiler","GCC"},{"version",__VERSION__}};
#endif
#if defined(_WIN32)
    info["os"]="Windows";
#else
    info["os"]="Unix-like";
#endif
#if defined(__OPTIMIZE__)
    info["optimizationMacro"]=true;
#else
    info["optimizationMacro"]=false;
#endif
    info["cppStandard"]=__cplusplus;
    info["compiledAt"]=std::string(__DATE__)+" "+__TIME__;
    return info;
}
}
int main(int argc,char** argv) {
    if (argc!=5) {
        std::cerr << "Usage: nightway_benchmark <cases.json> <repeats 1..500> <warmups 0..50> <output.json>\n";
        return 1;
    }
    try {
        const int repeats=parseBounded(argv[2],1,500), warmups=parseBounded(argv[3],0,50);
        std::ifstream input(argv[1]);
        if (!input) throw std::runtime_error("Cannot open benchmark cases");
        const auto config=json::parse(input);
        const auto& cases=nightway::data::array(config.at("cases"),"cases");
        if (cases.empty() || cases.size()>100) throw std::invalid_argument("Need 1..100 benchmark cases");
        const auto graphStarted=std::chrono::steady_clock::now();
        const auto graph=buildGraph();
        const auto graphUs=std::chrono::duration_cast<std::chrono::microseconds>(
            std::chrono::steady_clock::now()-graphStarted).count();
        std::unordered_set<std::string> ids;
        const nightway::LandmarkIndex landmarks(graph);
        json report={{"schemaVersion",2},{"prototype",false},{"repeats",repeats},{"warmups",warmups},
                     {"alt",{{"objective","time"},{"landmarks",landmarks.landmarkIds()},
                        {"preprocessingUs",landmarks.preparationUs()},{"distanceTableBytes",landmarks.distanceTableBytes()},
                        {"reusedAcrossQueries",true}}},
                     {"compiler",compilerInfo()},{"graph",{{"nodes",graph.nodeCount()},{"edges",graph.edgeCount()},
                      {"constructionUs",graphUs},{"minimumMinutesPerKm",nightway::minimumMinutesPerKm(graph)}}},
                     {"order","rotating method order per round"},{"cases",json::array()}};
        for (const auto& test : cases) {
            const auto id=nightway::data::text(test.at("id"),"case.id");
            const auto start=nightway::data::text(test.at("start"),"case.start");
            const auto end=nightway::data::text(test.at("end"),"case.end");
            const int budget=nightway::data::count(test.at("budget"),"case.budget");
            const int walk=nightway::data::count(test.at("maxWalk"),"case.maxWalk");
            if (!ids.insert(id).second || !graph.getNode(start) || !graph.getNode(end))
                throw std::invalid_argument("Duplicate case id or unknown query node");
            json entry={{"query",test},{"verified",true},{"methods",json::object()}};
            std::array<json,methods.size()> baseline;
            for (int round=0; round<warmups+repeats; ++round) {
                std::array<nightway::SearchResults,methods.size()> outcomes;
                for (std::size_t offset=0; offset<methods.size(); ++offset) {
                    const auto index=(static_cast<std::size_t>(round)+offset)%methods.size();
                    const auto& method=methods[index];
                    const auto started=std::chrono::steady_clock::now();
                    outcomes[index]=nightway::searchPaths(graph,start,end,budget,walk,
                        method.objective,method.astar,method.pareto,100000,
                        index==methods.size()-1 ? &landmarks : nullptr);
                    const auto wallNs=std::chrono::duration_cast<std::chrono::nanoseconds>(
                        std::chrono::steady_clock::now()-started).count();
                    const auto& result=outcomes[index];
                    if (!result.complete) throw std::runtime_error("Benchmark search label limit reached");
                    for (const auto& path : result.paths)
                        nightway::benchmark::verifyPath(path,start,end,budget,walk);
                    const auto signature=signatures(result);
                    if (round==0) baseline[index]=signature;
                    else if (signature!=baseline[index]) throw std::runtime_error("Repeat produced a different route outcome");
                    if (round>=warmups) {
                        auto& samples=entry["methods"][method.name]["samples"];
                        if (samples.is_null()) samples=json::array();
                        samples.push_back({{"round",round-warmups},{"orderPosition",offset},{"wallNs",wallNs},
                            {"engineUs",result.elapsedUs},{"heuristicSetupUs",result.heuristicSetupUs},
                            {"expandedLabels",result.expandedLabels},{"generatedLabels",result.generatedLabels}});
                    }
                }
                nightway::benchmark::verify(outcomes[0],outcomes[1],outcomes[2],outcomes[3],outcomes[4]);
                if (nightway::benchmark::metrics(outcomes[5])!=nightway::benchmark::metrics(outcomes[1]))
                    throw std::runtime_error("ALT outcome disagrees with Dijkstra time minimum");
            }
            for (std::size_t i=0;i<methods.size();++i) entry["methods"][methods[i].name]["outcome"]=baseline[i];
            report["cases"].push_back(std::move(entry));
            std::cout << "Verified " << id << " (" << repeats << " measured rounds)\n";
        }
        // The runner supplies a fresh temporary path and atomically publishes it after validation.
        std::ofstream output(argv[4]);
        if (!output) throw std::runtime_error("Cannot open benchmark output");
        output << report.dump(2) << '\n';
        output.flush();
        if (!output) throw std::runtime_error("Cannot save benchmark output");
        return 0;
    } catch (const std::exception& error) {
        std::cerr << "Benchmark failed: " << error.what() << '\n';
        return 1;
    }
}
