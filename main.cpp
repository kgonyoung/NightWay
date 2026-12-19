#include <iostream>
#include <fstream>
#include <iomanip>
#include <sstream>
#include <limits>
#include <algorithm>
#include <cmath>
#include <cctype>
#include <nlohmann/json.hpp>
#include "src/graph.h"
#include "src/dijkstra.h"
#include "src/astar.h"
#include "src/route_graph.h"
#include "src/mobility.h"
#include "src/pareto.h"
#include "src/alt.h"
#include "src/taxi.h"

using json = nlohmann::json;

// =====================
// double → 문자열 (소수점 6자리)
// =====================
std::string dtos(double v) {
    std::ostringstream oss;
    oss << std::fixed << std::setprecision(6) << v;
    return oss.str();
}

// =====================
// PathResult → JSON 변환 (좌표 포함)
// =====================
json pathToJson(const std::string &label, const std::string &algo,
                const PathResult *r, const TransportGraph &graph,
                const nightway::SearchTiming* timing = nullptr)
{
    json path;
    path["label"] = label;
    path["algo"] = algo;
    path["totalCost"] = r->totalCost;
    path["totalTime"] = r->totalTime;
    path["totalDistance"] = r->totalDistance;
    path["visitedCount"] = r->visitedCount;
    path["elapsedUs"] = r->elapsedUs;
    path["steps"] = json::array();
    path["busBoardings"] = 0;
    path["bikeRentals"] = 0;
    path["totalWalkTime"] = 0;

    long long clock = timing ? timing->departureServiceMinute : 0;
    int totalWait = 0;
    for (size_t i = 0; i < r->steps.size(); ++i) {
        auto &s = r->steps[i];
        const Node* fromNode = graph.getNode(s.fromId);
        const Node* toNode   = graph.getNode(s.toId);

        json step = {
            {"from", s.fromId},
            {"fromName", s.fromName},
            {"fromLat", fromNode ? fromNode->lat : 0.0},
            {"fromLng", fromNode ? fromNode->lng : 0.0},
            {"to", s.toId},
            {"toName", s.toName},
            {"toLat", toNode ? toNode->lat : 0.0},
            {"toLng", toNode ? toNode->lng : 0.0},
            {"mode", modeToString(s.mode)},
            {"routeId", s.routeId},
            {"busBoarding", s.busBoarding},
            {"bikeAction", bikeActionToString(s.bikeAction)},
            {"distance", s.distance},
            {"cost", s.cost},
            {"time", s.time}
        };
        step["routingSource"] = s.routingSource;
        step["geometry"] = json::array();
        for (const auto& point : s.geometry)
            step["geometry"].push_back({point.lat, point.lng});
        path["steps"].push_back(std::move(step));
        if (timing) {
            auto& step = path["steps"].back();
            step["waitTime"] = s.waitTime;
            step["travelTime"] = s.time-s.waitTime;
            step["startServiceMinute"] = clock;
            step["departureServiceMinute"] = clock+s.waitTime;
            clock += s.time;
            step["arrivalServiceMinute"] = clock;
            totalWait += s.waitTime;
        }
        if (s.busBoarding) path["busBoardings"] = path["busBoardings"].get<int>() + 1;
        if (s.bikeAction == BikeAction::RENT) path["bikeRentals"] = path["bikeRentals"].get<int>() + 1;
        if (s.mode == Mode::WALK) path["totalWalkTime"] = path["totalWalkTime"].get<int>() + s.time;
    }
    if (timing) {
        path["totalWaitTime"] = totalWait;
        path["arrivalServiceMinute"] = clock;
        path["arrivalTime"] = nightway::serviceClock(clock);
    }

    return path;
}

// =====================
// JSON 파일 저장
// =====================
bool saveJson(const std::string &filename,
              const std::string &start,
              const std::string &end,
              const TransportGraph &graph,
              int budget,
              int maxWalkTime,
              const std::vector<json> &paths,
              const nightway::SearchResults& pareto,
              const std::vector<json>& paretoPaths,
              const nightway::LandmarkIndex& landmarks,
              const nightway::SearchResults& alt,
              const PathResult* minimumCostPath,
              const PathResult* fastestAffordablePath,
              const std::string& taxiBasis, bool allowBike)
{
    std::ofstream f(filename);
    if (!f.is_open()) {
        std::cerr << "JSON 파일을 열 수 없습니다: " << filename << "\n";
        return false;
    }

    const Node *startNode = graph.getNode(start);
    const Node *endNode = graph.getNode(end);
    json output;
    output["schemaVersion"] = 2;
    output["query"] = {
        {"start", start},
        {"startName", startNode ? startNode->name : start},
        {"end", end},
        {"endName", endNode ? endNode->name : end},
        {"budget", budget},
        {"maxWalkTime", maxWalkTime}
    };
    if (startNode) {
        output["query"]["startLat"] = startNode->lat;
        output["query"]["startLng"] = startNode->lng;
    }
    if (endNode) {
        output["query"]["endLat"] = endNode->lat;
        output["query"]["endLng"] = endNode->lng;
    }
    output["paths"] = paths;
    const bool affordable = minimumCostPath && minimumCostPath->totalCost <= budget;
    const int minimumRequiredCost = minimumCostPath ? minimumCostPath->totalCost : 0;
    const int fastestAffordableCost = fastestAffordablePath ? fastestAffordablePath->totalCost : 0;
    output["budgetAnalysis"] = {
        {"version", "budget-fit-v1"},
        {"requestedBudget", budget},
        {"affordable", affordable},
        {"minimumRequiredCost", minimumCostPath ? json(minimumRequiredCost) : json(nullptr)},
        {"shortfall", minimumCostPath ? std::max(0, minimumRequiredCost - budget) : 0},
        {"fastestAffordableCost", fastestAffordablePath ? json(fastestAffordableCost) : json(nullptr)},
        {"remainingAfterFastest", fastestAffordablePath ? json(budget - fastestAffordableCost) : json(nullptr)},
        {"limitingConstraint", affordable ? "none" : minimumCostPath ? "budget" : "walk-or-connectivity"}
    };
    output["additionalPaths"] = json::array();
    for (const auto& result : alt.paths) {
        output["additionalPaths"].push_back(pathToJson("ALT 최단시간","alt",&result,graph));
    }
    output["altSearch"] = {
        {"version","directed-time-landmarks-v1"},{"objective","time"},
        {"landmarks",landmarks.landmarkIds()},{"preprocessingUs",landmarks.preparationUs()},
        {"distanceTableBytes",landmarks.distanceTableBytes()},
        {"complete",alt.complete},{"verifiedAgainstDijkstra",true},
        {"expandedLabels",alt.expandedLabels},{"generatedLabels",alt.generatedLabels},
        {"elapsedUs",alt.elapsedUs},{"candidateCount",alt.paths.size()},
        {"preprocessingReusedAcrossQueries",false}
    };
    output["paretoPaths"] = paretoPaths;
    output["paretoSearch"] = {
        {"objectives", {"cost", "time"}},
        {"complete", pareto.complete},
        {"labelLimit", 100000},
        {"expandedLabels", pareto.expandedLabels},
        {"generatedLabels", pareto.generatedLabels},
        {"elapsedUs", pareto.elapsedUs},
        {"candidateCount", paretoPaths.size()}
    };
    output["fareModel"] = {
        {"version", "bus-boarding-v1"},
        {"busCharging", "per_boarding"},
        {"transferDiscount", false},
        {"description", "같은 노선 연속 탑승 1회 과금, 노선 변경 또는 하차 후 재탑승 시 다시 과금"}
    };
    output["dataModel"] = {
        {"sourceKind", "official-static-snapshot"},
        {"prototype", false},
        {"estimatedTravelTimes", true},
        {"busWaitingTimeIncluded", false},
        {"syntheticServices", json::array()},
        {"graphNodes", graph.nodeCount()},
        {"graphEdges", graph.edgeCount()}
    };
    if (!taxiBasis.empty()) {
        const auto& bikes = graph.getBikeDataInfo();
        output["mobilityComparison"] = {
            {"taxiBasis", taxiBasis},
            {"bikeBasis", bikes.extendedTickets ? "road" : bikes.loadedStations ? "estimate" : "none"}
        };
        if (!allowBike) output["mobilityComparison"]["allowBike"] = false;
        output["dataModel"]["bikeStations"] = bikes.loadedStations;
        output["dataModel"]["unknownReturnStations"] = bikes.unknownReturnStations;
        if (bikes.loadedStations > 0) {
            output["dataModel"]["bikeSource"] = bikes.source.empty() ? "서울 공공자전거 저장 자료" : bikes.source;
            if (!bikes.fetchedAt.empty()) output["dataModel"]["bikeFetchedAt"] = bikes.fetchedAt;
            output["bikeModel"] = {
                {"version", "station-rental-v1"}, {"rentalFare", nightway::BIKE_RENTAL_FARE},
                {"handlingMinutesPerAction", nightway::BIKE_HANDLING_MINUTES},
                {"maxRideMinutes", nightway::MAX_BIKE_RIDE_MINUTES}
            };
            if (bikes.extendedTickets) {
                output["bikeModel"]["extendedRentalFare"] = nightway::EXTENDED_BIKE_RENTAL_FARE;
                output["bikeModel"]["extendedRideMinutes"] = nightway::EXTENDED_BIKE_RIDE_MINUTES;
            }
        }
    }
    const auto& busInfo = graph.getBusDataInfo();
    output["sourceSnapshot"] = {
        {"kind", "official-bus-route-stops"},
        {"sourceDate", busInfo.sourceDate.empty() ? json(nullptr) : json(busInfo.sourceDate)},
        {"fingerprint", busInfo.snapshotFingerprint},
        {"routes", busInfo.loadedRoutes},
        {"stopOccurrences", busInfo.loadedStopOccurrences}
    };
    const auto& routingInfo = graph.getRoutingDataInfo();
    output["routingModel"] = {
        {"version", "edge-route-cache-v1"},
        {"provider", routingInfo.provider.empty() ? json(nullptr) : json(routingInfo.provider)},
        {"generatedAt", routingInfo.generatedAt.empty() ? json(nullptr) : json(routingInfo.generatedAt)},
        {"routedEdges", routingInfo.routedEdges},
        {"walkEdges", routingInfo.walkEdges},
        {"bikeEdges", routingInfo.bikeEdges},
        {"taxiEdges", routingInfo.taxiEdges},
        {"strictRoadCoverage", routingInfo.strictRoadCoverage},
        {"prunedFallbackEdges", routingInfo.prunedFallbackEdges},
        {"fallbackEdgesRemain", routingInfo.routedEdges < graph.edgeCount()}
    };
    f << output.dump(2) << "\n";
    f.close();

    if (!f) {
        std::cerr << "JSON 파일 저장에 실패했습니다: " << filename << "\n";
        return false;
    }

    std::cout << "✅ JSON 저장: " << filename << "\n";
    return true;
}

// =====================
// 콘솔 입력 유틸
// =====================
std::string readStringDefault(const std::string &prompt,
                              const std::string &defaultValue)
{
    std::cout << prompt << " [" << defaultValue << "]: ";
    std::string value;
    std::getline(std::cin, value);
    return value.empty() ? defaultValue : value;
}

int parseNonnegativeInt(const std::string& value, const std::string& label) {
    if (value.empty() || !std::all_of(value.begin(), value.end(), [](unsigned char ch) { return std::isdigit(ch); }))
        throw std::invalid_argument(label + " must be a nonnegative integer");
    try {
        return std::stoi(value);
    } catch (const std::out_of_range&) {
        throw std::invalid_argument(label + " exceeds the supported integer range");
    }
}

double parseCoordinate(const std::string& value, double limit) {
    std::size_t parsed = 0;
    const double coordinate = std::stod(value, &parsed);
    if (parsed != value.size() || !std::isfinite(coordinate) || std::abs(coordinate) > limit)
        throw std::invalid_argument("집 좌표가 올바르지 않습니다.");
    return coordinate;
}

int readIntDefault(const std::string &prompt, int defaultValue)
{
    std::cout << prompt << " [" << defaultValue << "]: ";
    std::string line;
    std::getline(std::cin, line);

    if (line.empty()) return defaultValue;

    try {
        return parseNonnegativeInt(line, prompt);
    } catch (const std::invalid_argument&) {
        std::cout << "잘못된 숫자 입력입니다. 기본값 " << defaultValue << "을 사용합니다.\n";
        return defaultValue;
    }
}

std::string nodeNameOrId(const TransportGraph &graph, const std::string &id)
{
    const Node *node = graph.getNode(id);
    return node ? node->name : id;
}

bool containsText(const std::string &text, const std::string &keyword)
{
    return text.find(keyword) != std::string::npos;
}

std::vector<Node> searchNodes(const TransportGraph &graph, const std::string &keyword)
{
    std::vector<Node> matches;
    for (const auto &node : graph.getAllNodes()) {
        if (containsText(node.id, keyword) || containsText(node.name, keyword)) {
            matches.push_back(node);
        }
    }

    std::sort(matches.begin(), matches.end(), [](const Node &a, const Node &b) {
        return a.id < b.id;
    });
    return matches;
}

void printNodeCandidates(const std::vector<Node> &nodes, size_t maxCount = 12)
{
    size_t count = std::min(maxCount, nodes.size());
    for (size_t i = 0; i < count; ++i) {
        std::cout << "  " << (i + 1) << ". " << nodes[i].id
                  << " | " << nodes[i].name << "\n";
    }
    if (nodes.size() > maxCount) {
        std::cout << "  ... " << (nodes.size() - maxCount)
                  << "개 더 있음. 검색어를 더 구체적으로 입력하세요.\n";
    }
}

std::string chooseNode(const TransportGraph &graph,
                       const std::string &prompt,
                       const std::string &defaultId)
{
    while (true) {
        std::string input = readStringDefault(prompt, defaultId);
        if (graph.getNode(input)) return input;

        std::vector<Node> matches = searchNodes(graph, input);
        if (matches.empty()) {
            std::cout << "검색 결과가 없습니다: " << input << "\n";
            continue;
        }

        if (matches.size() == 1) {
            std::cout << "선택됨: " << matches[0].id
                      << " | " << matches[0].name << "\n";
            return matches[0].id;
        }

        std::cout << "검색 결과 " << matches.size() << "개:\n";
        printNodeCandidates(matches);
        std::cout << "번호 또는 노드 ID를 입력하세요: ";

        std::string selection;
        std::getline(std::cin, selection);
        if (selection.empty()) {
            std::cout << "선택이 취소되었습니다. 다시 입력하세요.\n";
            continue;
        }

        if (graph.getNode(selection)) return selection;

        std::istringstream iss(selection);
        size_t index = 0;
        if (iss >> index && index >= 1 && index <= matches.size()) {
            return matches[index - 1].id;
        }

        std::cout << "잘못된 선택입니다. 다시 입력하세요.\n";
    }
}

// =====================
// 메인
// =====================
int main(int argc, char *argv[])
{
    std::cout << "=== NightWay ===\n";
    std::cout << "심야 다중 교통수단 최적 경로 탐색 시스템\n\n";

    TransportGraph graph;
    try {
        graph = buildGraph();
    } catch (const std::exception& error) {
        std::cerr << "교통 데이터 로드 실패: " << error.what() << "\n";
        return 1;
    }

    std::cout << "그래프 구성: 노드 " << graph.nodeCount()
              << "개, 엣지 " << graph.edgeCount() << "개\n";
    std::cout << "출발지/도착지는 노드 ID 또는 이름 일부로 검색할 수 있습니다.\n";
    std::cout << "검색 예시: 홍대입구, 서울역, 신촌\n";
    std::cout << "값을 입력하지 않고 Enter를 누르면 기본값으로 실행됩니다.\n\n";

    std::string start;
    std::string end;
    int budget;
    int maxWalkTime;
    std::string outputPath = "output/results.json";
    const std::string modeOption = argc >= 7 ? argv[argc - 2] : "";
    const bool compareModes = modeOption == "--compare-modes" || modeOption == "--compare-modes-without-bike";
    const bool allowBike = modeOption != "--compare-modes-without-bike";
    std::string roadCache;
    if (compareModes) {
        roadCache = argv[argc - 1];
        if (roadCache == "-") roadCache.clear();
        argc -= 2;
    }
    const bool homeRoute = argc == 9 && std::string(argv[6]) == "--home"
        && std::string(argv[2]) == HOME_NODE_ID;
    if (argc != 1 && argc != 5 && argc != 6 && !homeRoute) {
        std::cerr << "사용법: nightway <출발 정류소 ID> <도착 정류소 ID> <예산: 0 이상 정수> <최대 도보: 0 이상 정수> [결과 JSON]\n"
                  << "집까지: nightway <출발 정류소 ID> NIGHTWAY_HOME <예산> <최대 도보> <결과 JSON> --home <위도> <경도>\n";
        return 1;
    }
    if (argc >= 5) {
        start = argv[1];
        end = argv[2];
        try {
            budget = parseNonnegativeInt(argv[3], "budget");
            maxWalkTime = parseNonnegativeInt(argv[4], "maxWalkTime");
        } catch (const std::invalid_argument& error) {
            std::cerr << "입력 오류: " << error.what() << "\n";
            return 1;
        }
        if (argc >= 6) outputPath = argv[5];
        if (isGoyangPlace(start) || isGoyangPlace(end)) {
            try {
                connectGoyangPlaces(graph);
            } catch (const std::exception& error) {
                std::cerr << "고양 장소 데이터 오류: " << error.what() << '\n';
                return 1;
            }
        }
        if (!graph.getNode(start)) {
            std::cout << "출발 노드를 찾을 수 없습니다: " << start << "\n";
            return 1;
        }
        if (homeRoute) {
            try {
                connectHome(graph, parseCoordinate(argv[7], 90), parseCoordinate(argv[8], 180), maxWalkTime);
            } catch (const std::exception& error) {
                std::cerr << "집 도착점 오류: " << error.what() << '\n';
                return 1;
            }
        }
        if (!graph.getNode(end)) {
            std::cout << "도착 노드를 찾을 수 없습니다: " << end << "\n";
            return 1;
        }
    } else {
        start = chooseNode(graph, "출발지 검색/정류소 ID", "SEOUL_STOP_113000414");
        end   = chooseNode(graph, "도착지 검색/정류소 ID", "SEOUL_STOP_101000028");
        budget        = readIntDefault("예산(원)", 40000);
        maxWalkTime   = readIntDefault("최대 도보 시간(분)", 30);
    }

    std::string taxiBasis;
    if (compareModes) {
        try {
            taxiBasis = connectTripModes(graph, start, end, roadCache, allowBike);
        } catch (const std::exception& error) {
            std::cerr << "교통수단 연결 실패: " << error.what() << '\n';
            return 1;
        }
    }

    const nightway::SearchTiming* context=nullptr;

    std::cout << "\n=== 경로 탐색 ===\n";
    std::cout << "출발: " << nodeNameOrId(graph, start)
              << " → 도착: " << nodeNameOrId(graph, end) << "\n";
    std::cout << "예산: " << budget << "원 | 최대 도보: " << maxWalkTime << "분\n\n";

    PathResult *d_cost = nightway::shortestPath(graph, start, end, budget, maxWalkTime, "cost",false,context);
    PathResult *d_time = nightway::shortestPath(graph, start, end, budget, maxWalkTime, "time",false,context);
    PathResult *a_cost = nightway::shortestPath(graph, start, end, budget, maxWalkTime, "cost",true,context);
    PathResult *a_time = nightway::shortestPath(graph, start, end, budget, maxWalkTime, "time",true,context);
    PathResult *minimumCostDiagnostic = nullptr;
    const PathResult *minimumCostPath = d_cost;
    if (!minimumCostPath && budget < std::numeric_limits<int>::max()) {
        minimumCostDiagnostic = nightway::shortestPath(
            graph, start, end, std::numeric_limits<int>::max(), maxWalkTime, "cost", false, context);
        minimumCostPath = minimumCostDiagnostic;
    }
    auto pareto = paretoSearch(graph, start, end, budget, maxWalkTime,100000,context);
    const nightway::LandmarkIndex landmarks(graph);
    auto alt=nightway::altSearch(graph,landmarks,start,end,budget,maxWalkTime,context);
    const bool altMatches=alt.paths.empty() ? d_time==nullptr
        : d_time && alt.paths.front().totalCost==d_time->totalCost && alt.paths.front().totalTime==d_time->totalTime;
    if (!altMatches) {
        std::cerr << "ALT/Dijkstra 최단시간 결과 불일치: 결과를 저장하지 않습니다.\n";
        delete d_cost; delete d_time; delete a_cost; delete a_time;
        delete minimumCostDiagnostic;
        return 1;
    }

    std::cout << "[Dijkstra - 최저가]\n";
    if (d_cost) { d_cost->print(); d_cost->printStats(); } else std::cout << "경로 없음\n";

    std::cout << "\n[Dijkstra - 최단시간]\n";
    if (d_time) { d_time->print(); d_time->printStats(); } else std::cout << "경로 없음\n";

    std::cout << "\n[A* - 최저가]\n";
    if (a_cost) { a_cost->print(); a_cost->printStats(); } else std::cout << "경로 없음\n";

    std::cout << "\n[A* - 최단시간]\n";
    if (a_time) { a_time->print(); a_time->printStats(); } else std::cout << "경로 없음\n";
    std::cout << "\n[ALT - 최단시간]\n";
    if (!alt.paths.empty()) { alt.paths.front().print(); alt.paths.front().printStats(); }
    else std::cout << "경로 없음\n";
    std::cout << "기준점 " << landmarks.landmarkIds().size() << "개 | 최초 전처리 "
              << landmarks.preparationUs() << "µs (탐색 시간과 별도)\n";

    std::vector<json> pathJsons;
    if (d_cost) pathJsons.push_back(pathToJson("Dijkstra 최저가",  "dijkstra", d_cost, graph,context));
    if (d_time) pathJsons.push_back(pathToJson("Dijkstra 최단시간", "dijkstra", d_time, graph,context));
    if (a_cost) pathJsons.push_back(pathToJson("A* 최저가",         "astar",    a_cost, graph,context));
    if (a_time) pathJsons.push_back(pathToJson("A* 최단시간",        "astar",    a_time, graph,context));

    std::vector<json> paretoJsons;
    for (size_t i = 0; i < pareto.paths.size(); ++i)
        paretoJsons.push_back(pathToJson("추천 후보 " + std::to_string(i+1), "pareto", &pareto.paths[i], graph,context));
    std::cout << "\n[Pareto 추천 후보] " << pareto.paths.size() << "개"
              << (pareto.complete ? " (탐색 완료)" : " (안전 한도 도달: 일부 후보)") << "\n";
    if (!saveJson(outputPath, start, end, graph, budget, maxWalkTime, pathJsons, pareto,
                  paretoJsons, landmarks, alt, minimumCostPath, d_time, taxiBasis, allowBike)) {
        delete d_cost; delete d_time;
        delete a_cost; delete a_time;
        delete minimumCostDiagnostic;
        return 1;
    }

    delete d_cost; delete d_time;
    delete a_cost; delete a_time;
    delete minimumCostDiagnostic;

    return 0;
}
