#include "../src/astar.h"
#include "../src/mobility.h"
#include <iostream>
#include <memory>
#include <limits>
#include <stdexcept>

int failures = 0;
int checks = 0;
void check(const std::string& label, bool ok) {
    ++checks;
    if (!ok) ++failures;
    std::cout << (ok ? "PASS " : "FAIL ") << label << '\n';
}
void station(TransportGraph& g, const std::string& id, int bikes = 1, bool canReturn = true) {
    g.addBikeStation(id, id, 37, 127, bikes, canReturn, true);
    g.addEdge(id, id, Mode::BIKE, 1000, 1, 0, "", BikeAction::RENT);
    g.addEdge(id, id, Mode::BIKE, 0, 1, 0, "", BikeAction::RETURN);
}
void ride(TransportGraph& g, const std::string& a, const std::string& b, int minutes) {
    g.addEdge(a, b, Mode::BIKE, 0, minutes, 1, "", BikeAction::RIDE);
}
using Search = PathResult* (*)(const TransportGraph&, const std::string&, const std::string&, int, int, const std::string&);
void cases(Search search, const std::string& algorithm) {
    for (const auto& objective : {"cost", "time"}) {
        const std::string p = algorithm + "/" + objective + ": ";
        TransportGraph g;
        station(g, "a"); station(g, "b", 0);
        g.addNode("goal", "goal", 37, 127);
        ride(g, "a", "b", 5);
        g.addEdge("b", "goal", Mode::BUS, 2150, 3, 1, "N13");
        std::unique_ptr<PathResult> r(search(g, "a", "goal", 3150, 0, objective));
        check(p+"rental/ride/return/board path", r && r->totalCost == 3150 && r->totalTime == 10);
        check(p+"all 4 actions explicit", r && r->steps.size() == 4
            && r->steps[0].bikeAction == BikeAction::RENT
            && r->steps[1].bikeAction == BikeAction::RIDE
            && r->steps[2].bikeAction == BikeAction::RETURN && r->steps[3].busBoarding);
        check(p+"charge rental exactly once", r && r->steps[0].cost == 1000
            && r->steps[1].cost == 0 && r->steps[2].cost == 0);
        r.reset(search(g, "a", "b", 1000, 0, objective));
        check(p+"destination requires return", r && r->steps.size() == 3 && r->totalTime == 7
            && r->steps.back().bikeAction == BikeAction::RETURN);
        r.reset(search(g, "a", "b", 999, 0, objective));
        check(p+"rental budget boundary", !r);
        r.reset(search(g, "b", "a", 1000, 0, objective));
        check(p+"empty station cannot rent", !r);
        TransportGraph empty;
        station(empty, "a", 0); station(empty, "b"); ride(empty, "a", "b", 5);
        r.reset(search(empty, "a", "b", 1000, 0, objective));
        check(p+"ride forbidden without rental", !r);
        TransportGraph blocked;
        station(blocked, "a"); station(blocked, "b", 0, false); ride(blocked, "a", "b", 5);
        blocked.addNode("goal", "goal", 37, 127);
        blocked.addEdge("b", "goal", Mode::WALK, 0, 1, 0);
        r.reset(search(blocked, "a", "goal", 1000, 5, objective));
        check(p+"cannot walk with unreturned bicycle", !r);
        r.reset(search(blocked, "a", "b", 1000, 5, objective));
        check(p+"cannot complete at blocked return station", !r);
        TransportGraph chain;
        station(chain, "a"); station(chain, "b", 0); station(chain, "c", 0);
        ride(chain, "a", "b", 30); ride(chain, "b", "c", 30);
        r.reset(search(chain, "a", "c", 1000, 0, objective));
        check(p+"two ride edges one fee and 60 minute boundary", r && r->totalCost == 1000 && r->totalTime == 62);
        TransportGraph longRide;
        station(longRide, "a"); station(longRide, "b", 0); ride(longRide, "a", "b", 61);
        r.reset(search(longRide, "a", "b", 1000, 0, objective));
        check(p+"61 minute ride forbidden", !r);
        TransportGraph two;
        station(two, "a"); station(two, "b", 0); station(two, "c"); station(two, "d", 0);
        ride(two, "a", "b", 2); ride(two, "c", "d", 2);
        two.addEdge("b", "c", Mode::WALK, 0, 2, 0);
        r.reset(search(two, "a", "d", 2000, 2, objective));
        check(p+"return and rerent charges twice", r && r->totalCost == 2000 && r->totalTime == 10 && r->steps.size() == 7);
        r.reset(search(two, "a", "d", 1999, 2, objective));
        check(p+"second rental budget enforced", !r);
        TransportGraph resource;
        resource.addNode("s", "s", 37, 127);
        station(resource, "a"); station(resource, "b"); station(resource, "m", 0); station(resource, "g", 0);
        resource.addEdge("s", "a", Mode::WALK, 0, 0, 0);
        resource.addEdge("s", "b", Mode::WALK, 0, 20, 0);
        ride(resource, "a", "m", 50); ride(resource, "b", "m", 40); ride(resource, "m", "g", 20);
        r.reset(search(resource, "s", "g", 1000, 20, objective));
        check(p+"bike elapsed time is a dominance resource", r && r->totalTime == 82 && r->steps.front().toId == "b");
        r.reset(search(g, "missing", "missing", 1000, 0, objective));
        check(p+"missing identical endpoints rejected", !r);
        r.reset(search(g, "a", "a", -1, 0, objective));
        check(p+"negative budget rejected", !r);
        r.reset(search(g, "a", "a", 0, -1, objective));
        check(p+"negative walk limit rejected", !r);
        r.reset(search(g, "a", "a", 0, 0, objective));
        check(p+"station start=end requires no rental", r && r->steps.empty());
        TransportGraph overflow;
        for (const auto& id : {"s", "m", "g"}) overflow.addNode(id, id, 37, 127);
        overflow.addEdge("s", "m", Mode::BUS, 0, std::numeric_limits<int>::max(), 0);
        overflow.addEdge("m", "g", Mode::WALK, 0, 1, 0);
        r.reset(search(overflow, "s", "g", 0, std::numeric_limits<int>::max(), objective));
        check(p+"time overflow rejected", !r);
    }
}
int main() {
    cases(dijkstra, "Dijkstra"); cases(astar, "A*");
    TransportGraph fast;
    fast.addNode("s", "s", 0, 0); fast.addNode("m", "m", 0, 90); fast.addNode("g", "g", 0, 1);
    fast.addEdge("s", "g", Mode::TAXI, 0, 10, 1);
    fast.addEdge("s", "m", Mode::BUS, 0, 1, 1);
    fast.addEdge("m", "g", Mode::BUS, 0, 1, 1);
    std::unique_ptr<PathResult> r(astar(fast, "s", "g", 0, 0, "time"));
    check("A* fast-edge regression returns 2, not 10 minutes", r && r->totalTime == 2);
    fast.addEdge("s", "g", Mode::BUS, 0, 0, 1);
    r.reset(astar(fast, "s", "g", 0, 0, "time"));
    check("A* zero-minute geographical edge is safe", r && r->totalTime == 0);
    for (int kind = 0; kind < 5; ++kind) {
        bool rejected = false;
        try {
            if (kind == 0) fast.addEdge("s", "g", Mode::WALK, -1, 1, 0);
            if (kind == 1) fast.addEdge("s", "g", Mode::WALK, 0, -1, 0);
            if (kind == 2) fast.addEdge("s", "g", Mode::WALK, 0, 1, -1);
            if (kind == 3) fast.addNode("bad", "bad", std::numeric_limits<double>::quiet_NaN(), 0);
            if (kind == 4) fast.addBikeStation("bad", "bad", 37, 127, -1);
        } catch (const std::invalid_argument&) { rejected = true; }
        check("invalid graph resources rejected " + std::to_string(kind), rejected);
    }
    std::cout << "Checks: " << checks << ", failures: " << failures << '\n';
    return failures ? 1 : 0;
}
