"""Synthetic, fixed-duration bus schedules only; no real calendar or live feed."""
from __future__ import annotations
import re
from data_validation import MAX_INT, array, count, record, text


def night_departure_minute(clock):
    if not isinstance(clock,str) or not re.fullmatch(r"[0-2][0-9]:[0-5][0-9]",clock):
        raise ValueError("출발시각은 HH:MM 형식이어야 합니다.")
    hour,minute=map(int,clock.split(":"))
    if hour>23: raise ValueError("출발시각은 00:00~23:59 범위여야 합니다.")
    result=hour*60+minute
    return result+1440 if result<1080 else result


def service_clock(minute):
    day,within=divmod(minute,1440)
    return (f"+{day}일 " if day else "")+f"{within//60:02}:{within%60:02}"


def clock_count(value,field):
    if type(value) is not int or not 0<=value<=MAX_INT+2879:
        raise ValueError(field+": 운행일 시각 범위를 벗어났습니다.")
    return value


def validate_time_model(data):
    query=data["query"]
    departure=night_departure_minute(query.get("departureTime"))
    if clock_count(query.get("departureServiceMinute"),"query.departureServiceMinute")!=departure:
        raise ValueError("출발시각과 운행일 분 값이 다릅니다.")
    model=record(data.get("timeModel"),"timeModel")
    if (model.get("version")!="scheduled-bus-v1" or model.get("synthetic") is not True
            or type(model.get("serviceDayStartHour")) is not int or model["serviceDayStartHour"]!=18
            or "calendarDate" not in model or model["calendarDate"] is not None
            or model.get("fixedRideDurations") is not True or model.get("waitingAllowed") is not True
            or model.get("futureServiceDaysIncluded") is not False):
        raise ValueError("가상 운행표 모델·운행일·대기 조건이 올바르지 않습니다.")
    text(model.get("source"),"timeModel.source")
    if data["dataModel"].get("busWaitingTimeIncluded") is not True or data["dataModel"].get("prototype") is not True:
        raise ValueError("가상 운행표·대기시간 포함 표시가 필요합니다.")
    services={}
    for service in array(model.get("services"),"timeModel.services"):
        record(service,"service")
        route=text(service.get("routeId"),"service.routeId")
        if route in services: raise ValueError("가상 운행표 노선 중복")
        first=count(service.get("firstDeparture"),"service.firstDeparture")
        last=count(service.get("lastDeparture"),"service.lastDeparture")
        headway=count(service.get("headwayMinutes"),"service.headwayMinutes")
        if not 0<=first<=last<=2879 or not 1<=headway<=1440 or (last-first)%headway:
            raise ValueError("가상 운행표 첫차·막차·배차 간격이 올바르지 않습니다.")
        stops={}; offsets=[]
        for stop in array(service.get("stops"),"service.stops"):
            record(stop,"stop")
            id=text(stop.get("id"),"stop.id")
            offset=count(stop.get("offsetMinutes"),"stop.offsetMinutes")
            if id in stops or offset>MAX_INT-2879 or (offsets and offset<offsets[-1]):
                raise ValueError("가상 운행표 정류소 순서·오프셋이 올바르지 않습니다.")
            stops[id]=len(offsets); offsets.append(offset)
        if len(offsets)<2 or offsets[0]!=0: raise ValueError("가상 운행표에는 0분 기점과 다음 정류소가 필요합니다.")
        services[route]=(first,last,headway,stops,offsets)
    return departure,services


def validate_path_timing(path,context):
    clock,services=context
    total_wait=0; active_route=""; vehicle_origin=None
    for step in path["steps"]:
        wait=count(step.get("waitTime"),"step.waitTime")
        travel=count(step.get("travelTime"),"step.travelTime")
        if travel+wait!=step["time"]: raise ValueError("이동시간과 대기시간 합계가 단계 시간과 다릅니다.")
        expected=(clock,clock+wait,clock+wait+travel)
        actual=tuple(clock_count(step.get(field),"step."+field) for field in
                     ("startServiceMinute","departureServiceMinute","arrivalServiceMinute"))
        if actual!=expected: raise ValueError("단계별 출발·탑승·도착시각이 연결되지 않습니다.")
        if step["mode"]=="버스":
            route=step["routeId"]
            if route not in services: raise ValueError("버스 노선의 가상 운행표가 없습니다.")
            first,last,headway,stops,offsets=services[route]
            a=stops.get(step["from"]); b=stops.get(step["to"])
            if a is None or b is None or b!=a+1 or travel!=offsets[b]-offsets[a]:
                raise ValueError("버스 정류소 연결·주행시간이 가상 운행표와 다릅니다.")
            offset=offsets[a]
            if route!=active_route:
                first_at=first+offset
                next_at=first_at+max(0,(clock-first_at+headway-1)//headway)*headway
                if next_at>last+offset or clock+wait!=next_at:
                    raise ValueError("다음 버스 출발편·막차·대기시간이 일치하지 않습니다.")
                vehicle_origin=next_at-offset
            elif wait or clock!=vehicle_origin+offset:
                raise ValueError("계속 탑승 중 중복 대기 또는 다른 출발편으로 변경되었습니다.")
            active_route=route
        else:
            if wait: raise ValueError("버스 이외 단계에 버스 대기시간이 포함되었습니다.")
            active_route=""; vehicle_origin=None
        total_wait+=wait; clock=expected[2]
    if count(path.get("totalWaitTime"),"path.totalWaitTime")!=total_wait:
        raise ValueError("총 대기시간과 단계별 합계가 다릅니다.")
    if (clock_count(path.get("arrivalServiceMinute"),"path.arrivalServiceMinute")!=clock
            or path.get("arrivalTime")!=service_clock(clock)):
        raise ValueError("경로의 도착시각과 단계별 합계가 다릅니다.")
