#pragma once
#include "graph.h"
#include <algorithm>
#include <map>
#include <optional>
#include <stdexcept>
#include <unordered_set>

namespace nightway {
inline int parseClockMinutes(const std::string& value,int maxHour=47) {
    if (value.size()!=5 || value[2]!=':' || value[0]<'0' || value[0]>'9'
        || value[1]<'0' || value[1]>'9' || value[3]<'0' || value[3]>'9' || value[4]<'0' || value[4]>'9')
        throw std::invalid_argument("Time must use HH:MM");
    const int hour=(value[0]-'0')*10+value[1]-'0',minute=(value[3]-'0')*10+value[4]-'0';
    if (hour>maxHour || minute>59) throw std::invalid_argument("Time outside supported hour/minute range");
    return hour*60+minute;
}
inline int nightDepartureMinute(const std::string& clock) {
    const int minute=parseClockMinutes(clock,23);
    return minute<18*60 ? minute+24*60 : minute;
}
inline std::string serviceClock(long long minute) {
    if (minute<0) throw std::invalid_argument("Negative service minute");
    const auto day=minute/(24*60),hour=minute/60%24,part=minute%60;
    return (day ? "+"+std::to_string(day)+"일 " : "")
        +(hour<10 ? "0" : "")+std::to_string(hour)+":"+(part<10 ? "0" : "")+std::to_string(part);
}
struct ServicePlan {
    std::string routeId;
    int firstDeparture;
    int lastDeparture;
    int headwayMinutes;
};
struct ScheduledStop { std::string id; int offsetMinutes; };
struct RouteSchedule {
    ServicePlan plan;
    std::vector<ScheduledStop> stops;
    std::unordered_map<std::string,int> offsets;
};
// Fixed ride durations, no overtaking, a finite set of departures, unlimited
// pre-boarding waiting. Missing/branched/cyclic services are rejected rather
// than silently treated as always available. Calendar dates are not modeled.
class BusTimetable {
public:
    BusTimetable(const TransportGraph& graph,const std::vector<ServicePlan>& plans,
                 const std::string& source="synthetic_test_timetable")
        : token(graph.structureToken()),sourceName(source) {
        if (source.empty()) throw std::invalid_argument("Timetable source must be explicit");
        std::map<std::string,std::vector<std::pair<std::string,Edge>>> services;
        for (const auto& node : graph.getAllNodes()) for (const auto& edge : graph.getEdges(node.id))
            if (edge.mode==Mode::BUS) {
                if (edge.routeId.empty()) throw std::invalid_argument("Scheduled buses require route IDs");
                services[edge.routeId].emplace_back(node.id,edge);
            }
        for (const auto& plan : plans) {
            if (plan.routeId.empty() || routes.count(plan.routeId) || !services.count(plan.routeId)
                || plan.firstDeparture<0 || plan.lastDeparture<plan.firstDeparture || plan.lastDeparture>47*60+59
                || plan.headwayMinutes<=0 || plan.headwayMinutes>24*60
                || (plan.lastDeparture-plan.firstDeparture)%plan.headwayMinutes!=0)
                throw std::invalid_argument("Invalid/duplicate/unknown timetable service: "+plan.routeId);
            std::map<std::string,Edge> outgoing;
            std::unordered_set<std::string> incoming,all;
            for (const auto& [from,edge] : services.at(plan.routeId)) {
                if (!outgoing.emplace(from,edge).second || !incoming.insert(edge.to).second)
                    throw std::invalid_argument("Scheduled route must be a single unbranched chain: "+plan.routeId);
                all.insert(from); all.insert(edge.to);
            }
            std::vector<std::string> origins;
            for (const auto& stop : all) if (!incoming.count(stop)) origins.push_back(stop);
            if (origins.size()!=1) throw std::invalid_argument("Scheduled route has cycle/disconnected components: "+plan.routeId);
            RouteSchedule schedule{plan,{}, {}};
            std::string current=origins.front(); long long offset=0;
            while (true) {
                if (offset>std::numeric_limits<int>::max()-2879 || schedule.offsets.count(current))
                    throw std::invalid_argument("Scheduled route cycle or duration overflow: "+plan.routeId);
                schedule.stops.push_back({current,static_cast<int>(offset)});
                schedule.offsets.emplace(current,static_cast<int>(offset));
                const auto next=outgoing.find(current);
                if (next==outgoing.end()) break;
                offset+=next->second.time; current=next->second.to;
            }
            if (schedule.stops.size()!=services.at(plan.routeId).size()+1)
                throw std::invalid_argument("Scheduled route contains disconnected component: "+plan.routeId);
            routes.emplace(plan.routeId,std::move(schedule));
        }
        if (routes.size()!=services.size()) throw std::invalid_argument("Every bus service needs an explicit timetable");
    }
    bool matches(const TransportGraph& graph) const { return token && token==graph.structureToken(); }
    const std::map<std::string,RouteSchedule>& schedules() const { return routes; }
    const std::string& source() const { return sourceName; }
    std::optional<int> waitingMinutes(const std::string& route,const std::string& stop,long long arrival) const {
        const auto found=routes.find(route);
        if (arrival<0 || found==routes.end()) return std::nullopt;
        const auto position=found->second.offsets.find(stop);
        if (position==found->second.offsets.end()) return std::nullopt;
        const auto& plan=found->second.plan;
        const long long first=static_cast<long long>(plan.firstDeparture)+position->second;
        const long long last=static_cast<long long>(plan.lastDeparture)+position->second;
        if (arrival>last) return std::nullopt;
        const long long delta=std::max(0LL,arrival-first);
        const long long next=first+(delta/plan.headwayMinutes+(delta%plan.headwayMinutes!=0))*plan.headwayMinutes;
        if (next>last || next-arrival>std::numeric_limits<int>::max()) return std::nullopt;
        return static_cast<int>(next-arrival);
    }
private:
    TransportGraph::StructureToken token;
    std::string sourceName;
    std::map<std::string,RouteSchedule> routes;
};
struct SearchTiming {
    const BusTimetable* timetable;
    int departureServiceMinute;
};
}
