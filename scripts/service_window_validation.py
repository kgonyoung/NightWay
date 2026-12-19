"""Validate official route-level owl-bus service windows.

These records are advisory.  They are not direction-specific departures and
must never be used as an exact waiting-time model.
"""
from __future__ import annotations

from datetime import date
import re

from data_validation import array, count, number, record, text
from time_validation import night_departure_minute


MODEL = "official-route-service-window"
OFFICIAL_SOURCE_URL = "https://news.seoul.go.kr/traffic/archives/27974"


def _iso_date(value, field):
    text(value, field)
    try:
        date.fromisoformat(value)
    except ValueError as error:
        raise ValueError(f"{field}: YYYY-MM-DD 날짜가 필요합니다.") from error
    return value


def validate_service_windows(data, bus_data=None):
    record(data, "serviceWindows")
    if data.get("schemaVersion") != 1 or data.get("model") != MODEL:
        raise ValueError("공식 운행시간 참고자료 모델이 올바르지 않습니다.")
    if (data.get("advisoryOnly") is not True
            or data.get("directionSpecific") is not False
            or data.get("exactDepartures") is not False):
        raise ValueError("운행시간 자료의 참고 전용·비정밀 표시가 필요합니다.")
    text(data.get("source"), "source")
    if data.get("sourceUrl") != OFFICIAL_SOURCE_URL:
        raise ValueError("공식 운행시간 출처 URL이 올바르지 않습니다.")
    _iso_date(data.get("sourceUpdatedAt"), "sourceUpdatedAt")
    _iso_date(data.get("retrievedAt"), "retrievedAt")
    text(data.get("note"), "note")

    calendar = record(data.get("calendar"), "calendar")
    if calendar.get("serviceDays") != "daily":
        raise ValueError("공식 운행일 표시는 daily여야 합니다.")
    overall_start = night_departure_minute(calendar.get("overallStart"))
    overall_end = night_departure_minute(calendar.get("overallEnd"))
    if overall_end <= overall_start:
        raise ValueError("전체 운행 종료시각은 시작시각보다 늦어야 합니다.")

    fare = record(data.get("fare"), "fare")
    if count(fare.get("adultCardWon"), "fare.adultCardWon") != 2500:
        raise ValueError("공식 성인 교통카드 요금은 2,500원이어야 합니다.")

    seen_names = set()
    seen_ids = set()
    services = array(data.get("services"), "services")
    for service in services:
        record(service, "service")
        route_name = text(service.get("routeName"), "service.routeName")
        route_id = text(service.get("routeId"), "service.routeId")
        if not re.fullmatch(r"N\d{2}", route_name):
            raise ValueError("심야버스 노선명은 N과 두 자리 숫자 형식이어야 합니다.")
        if route_name in seen_names or route_id in seen_ids:
            raise ValueError("공식 운행시간 노선명 또는 노선 ID가 중복됩니다.")
        seen_names.add(route_name)
        seen_ids.add(route_id)

        terminals = array(service.get("terminals"), "service.terminals")
        if len(terminals) != 2:
            raise ValueError("노선 기종점은 두 곳이어야 합니다.")
        for index, terminal in enumerate(terminals):
            text(terminal, f"service.terminals[{index}]")
        if count(service.get("vehicles"), "service.vehicles") < 1:
            raise ValueError("운행 차량 수는 1대 이상이어야 합니다.")
        if number(service.get("routeDistanceKm"), "service.routeDistanceKm") <= 0:
            raise ValueError("노선 거리는 0보다 커야 합니다.")
        minimum = count(service.get("headwayMinMinutes"), "service.headwayMinMinutes")
        maximum = count(service.get("headwayMaxMinutes"), "service.headwayMaxMinutes")
        if minimum < 1 or minimum > maximum:
            raise ValueError("배차간격 범위가 올바르지 않습니다.")
        first = night_departure_minute(service.get("firstDeparture"))
        last = night_departure_minute(service.get("lastDeparture"))
        if not overall_start <= first < last <= overall_end:
            raise ValueError("노선 운행시간이 전체 심야 운행 범위를 벗어났습니다.")

    if bus_data is not None:
        routes = array(record(bus_data, "nightbus").get("routes"), "nightbus.routes")
        expected = {(text(route.get("name"), "route.name"), text(route.get("id"), "route.id"))
                    for route in routes}
        actual = {(service["routeName"], service["routeId"]) for service in services}
        if actual != expected:
            raise ValueError("공식 정류소 자료와 운행시간 노선 집합이 다릅니다.")
    return data
