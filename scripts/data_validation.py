"""Strict snapshot validation shared by the web node list and data audit.

The C++ loader follows the same rules. Inventory is not rack capacity; missing
returnAvailable is unknown. Every station validates, even outside the demo area.
"""
from __future__ import annotations
import math

MAX_INT = 2_147_483_647


def text(value, field):
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"{field}: 비어 있지 않은 문자열이 필요합니다.")
    return value


def count(value, field):
    if type(value) is not int or not 0 <= value <= MAX_INT:
        raise ValueError(f"{field}: 정수 범위의 0 이상 값이 필요합니다.")
    return value


def number(value, field, bound=None):
    try:
        valid=(type(value) in (int,float) and (bound is None or abs(value)<=bound)
               and math.isfinite(value))
    except OverflowError:
        valid=False
    if not valid:
        raise ValueError(f"{field}: 유한한 범위 내 숫자가 필요합니다.")
    return value


def array(value, field):
    if not isinstance(value, list):
        raise ValueError(f"{field}: 배열이 필요합니다.")
    return value


def record(value, field):
    if not isinstance(value, dict):
        raise ValueError(f"{field}: 객체가 필요합니다.")
    return value


def location(value, field):
    record(value, field)
    text(value.get("id"), field+".id")
    text(value.get("name"), field+".name")
    number(value.get("lat"), field+".lat", 90)
    number(value.get("lng"), field+".lng", 180)


def validate_bus(data):
    record(data, "nightbus")
    count(data.get("fare"), "fare")
    stops={}; route_ids=set()
    for route in array(data.get("routes"), "routes"):
        record(route,"route")
        id=text(route.get("id"),"route.id")
        if id in route_ids:
            raise ValueError("중복 버스 노선 ID")
        route_ids.add(id)
        for stop in array(route.get("stops"), "route.stops"):
            location(stop,"stop")
            existing=stops.get(stop["id"])
            if existing and (existing["name"] != stop["name"]
                    or abs(existing["lat"]-stop["lat"]) > 1e-9
                    or abs(existing["lng"]-stop["lng"]) > 1e-9):
                raise ValueError("버스 정류소 ID의 좌표·이름이 서로 다릅니다.")
            stops[stop["id"]]=stop
    return data


def validate_bikes(data, existing_ids=()):
    record(data,"bike_stations")
    stations=array(data.get("stations"),"stations")
    for key in ("fetchedAt","source"):
        if data.get(key) is not None:
            text(data[key],key)
    if "total" in data and count(data["total"],"total") != len(stations):
        raise ValueError("따릉이 전체 건수와 배열 크기가 다릅니다.")
    ids=set(existing_ids)
    for station in stations:
        location(station,"station")
        id=station["id"]
        if id in ids:
            raise ValueError("중복 대여소 ID 또는 기존 노드와 충돌")
        ids.add(id)
        count(station.get("available"),"station.available")
        if "racks" in station:
            count(station["racks"],"station.racks")
        if station.get("returnAvailable") is not None and type(station["returnAvailable"]) is not bool:
            raise ValueError("returnAvailable: 참·거짓 또는 null이 필요합니다.")
    return data
