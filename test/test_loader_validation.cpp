#include "../src/loader.h"
#include <nlohmann/json.hpp>
#include <chrono>
#include <filesystem>
#include <fstream>
#include <functional>
#include <iostream>
#include <vector>

using json = nlohmann::json;
int main() {
    int checks=0, failures=0;
    auto check=[&](const std::string& label, bool ok) {
        ++checks; if (!ok) ++failures;
        std::cout << (ok ? "PASS " : "FAIL ") << label << '\n';
    };
    const auto directory=std::filesystem::temp_directory_path() /
        ("nightway-loader-"+std::to_string(std::chrono::steady_clock::now().time_since_epoch().count()));
    std::filesystem::create_directory(directory);
    struct Cleanup { std::filesystem::path path; ~Cleanup() { std::error_code e; std::filesystem::remove_all(path,e); } } cleanup{directory};
    const auto file=directory/"input.json";
    const json stop={{"id","s"},{"name","Stop"},{"lat",37.0},{"lng",127.0}};
    const json bus={{"fare",2150},{"routes",json::array({{{"id","N"},{"stops",json::array({stop})}}})}};
    const json station={{"id","b"},{"name","Bike"},{"lat",37.0},{"lng",127.001},{"available",1},{"racks",0}};
    const json bikes={{"stations",json::array({station})}};
    using Mutation=std::pair<std::string,std::function<void(json&)>>;
    auto rejects=[&](json data, bool isBus, const std::string& label) {
        std::ofstream(file) << data.dump();
        TransportGraph graph;
        graph.addNode("base","Base",37,127);
        graph.addNode("kept","Kept",37,127);
        graph.addEdge("base","kept",Mode::WALK,0,1,0);
        bool rejected=false;
        try {
            if (isBus) loadNightBus(graph,file.string());
            else loadBikeStations(graph,file.string(),std::vector<std::string>{"base"},1,3);
        } catch (const std::exception&) { rejected=true; }
        check(label+" rejected",rejected);
        check(label+" graph remains unchanged",graph.nodeCount()==2 && graph.edgeCount()==1
              && graph.getNode("kept") && graph.getBikeDataInfo().loadedStations==0);
    };
    for (const auto& [label,mutate] : std::vector<Mutation>{
        {"float fare",[](json& d){ d["fare"]=2150.9; }},
        {"boolean fare",[](json& d){ d["fare"]=true; }},
        {"negative fare",[](json& d){ d["fare"]=-1; }},
        {"overflow fare",[](json& d){ d["fare"]=4294967296ULL; }},
        {"routes object",[](json& d){ d["routes"]=json::object(); }},
        {"stops object",[](json& d){ d["routes"][0]["stops"]=json::object(); }},
        {"empty route",[](json& d){ d["routes"][0]["id"]=" "; }},
        {"empty stop",[](json& d){ d["routes"][0]["stops"][0]["id"]=""; }},
        {"empty name",[](json& d){ d["routes"][0]["stops"][0]["name"]="\t"; }},
        {"boolean latitude",[](json& d){ d["routes"][0]["stops"][0]["lat"]=true; }},
        {"latitude range",[](json& d){ d["routes"][0]["stops"][0]["lat"]=91; }},
        {"longitude range",[](json& d){ d["routes"][0]["stops"][0]["lng"]=-181; }},
        {"duplicate route",[](json& d){ d["routes"].push_back(d["routes"][0]); }},
        {"conflicting stop",[](json& d){ auto s=d["routes"][0]["stops"][0]; s["lat"]=38; d["routes"][0]["stops"].push_back(s); }},
        {"late malformed record",[](json& d){ d["routes"][0]["stops"].push_back({{"id","late"}}); }}
    }) { auto d=bus; mutate(d); rejects(d,true,label); }
    for (const auto& [label,mutate] : std::vector<Mutation>{
        {"stations object",[](json& d){ d["stations"]=json::object(); }},
        {"float inventory",[](json& d){ d["stations"][0]["available"]=1.5; }},
        {"boolean inventory",[](json& d){ d["stations"][0]["available"]=true; }},
        {"negative inventory",[](json& d){ d["stations"][0]["available"]=-1; }},
        {"overflow inventory",[](json& d){ d["stations"][0]["available"]=4294967296ULL; }},
        {"negative racks",[](json& d){ d["stations"][0]["racks"]=-1; }},
        {"empty station id",[](json& d){ d["stations"][0]["id"]=""; }},
        {"empty station name",[](json& d){ d["stations"][0]["name"]=""; }},
        {"string coordinates",[](json& d){ d["stations"][0]["lat"]="37"; }},
        {"far invalid coordinates",[](json& d){ d["stations"][0]["lat"]=95; }},
        {"far invalid return",[](json& d){ d["stations"][0]["lat"]=38; d["stations"][0]["returnAvailable"]=0; }},
        {"duplicate station",[](json& d){ auto s=d["stations"][0]; s["lat"]=38; d["stations"].push_back(s); }},
        {"existing node conflict",[](json& d){ d["stations"][0]["id"]="base"; }},
        {"metadata type",[](json& d){ d["source"]=123; }},
        {"empty provenance",[](json& d){ d["fetchedAt"]=""; }},
        {"incorrect total",[](json& d){ d["total"]=2; }},
        {"late malformed station",[](json& d){ d["stations"].push_back({{"id","late"}}); }}
    }) { auto d=bikes; mutate(d); rejects(d,false,label); }
    // Shared stops are allowed only if their identity and coordinates agree.
    auto shared=bus; auto other=shared["routes"][0]; other["id"]="M"; shared["routes"].push_back(other);
    std::ofstream(file) << shared.dump();
    TransportGraph graph;
    check("identical shared bus stops supported",loadNightBus(graph,file.string())==2150 && graph.nodeCount()==1);
    std::ofstream(file) << bikes.dump();
    graph.addNode("base","Base",37,127);
    loadBikeStations(graph,file.string(),std::vector<std::string>{"base"},1,3);
    check("availability exceeds racks still supported",graph.getNode("b") && graph.getNode("b")->availableBikes==1);
    std::cout << "Checks: " << checks << ", failures: " << failures << '\n';
    return failures ? 1 : 0;
}
