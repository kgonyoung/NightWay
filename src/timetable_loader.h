#pragma once
#include "timetable.h"
#include "data_validation.h"
#include <fstream>

namespace nightway {
inline BusTimetable parseDemoTimetable(const TransportGraph& graph,const nlohmann::json& config) {
    if (!config.at("schemaVersion").is_number_integer() || config.at("schemaVersion")!=1
        || config.at("synthetic")!=true || !config.at("synthetic").is_boolean()
        || config.at("serviceDayStartHour")!=18 || !config.at("serviceDayStartHour").is_number_integer())
        throw std::invalid_argument("Expected explicitly synthetic timetable v1, service-day boundary 18:00");
    const auto source=data::text(config.at("source"),"timetable.source");
    std::vector<ServicePlan> plans;
    for (const auto& item : data::array(config.at("services"),"timetable.services"))
        plans.push_back({data::text(item.at("routeId"),"service.routeId"),
            parseClockMinutes(data::text(item.at("firstDeparture"),"service.firstDeparture")),
            parseClockMinutes(data::text(item.at("lastDeparture"),"service.lastDeparture")),
            data::count(item.at("headwayMinutes"),"service.headwayMinutes")});
    return BusTimetable(graph,plans,source);
}
inline BusTimetable loadDemoTimetable(const TransportGraph& graph,const std::string& path) {
    std::ifstream input(path);
    if (!input) throw std::invalid_argument("Cannot open timetable: "+path);
    return parseDemoTimetable(graph,nlohmann::json::parse(input));
}
}
