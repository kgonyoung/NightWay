"""Validated Seoul bus route-path cache used only for map display.

Route-path coordinates come from Seoul's ``getRoutePath`` API.  They never
change the graph, travel time, fare, or recommendation order.
"""
from __future__ import annotations

import json
import math
import os
import re
import urllib.error
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET
from datetime import datetime, timezone
from pathlib import Path

from secret_redaction import redact_credentials


DEFAULT_URL = "http://ws.bus.go.kr/api/rest/busRouteInfo/getRoutePath"
OFFICIAL_SOURCE_URL = "https://data.seoul.go.kr/dataList/OA-1095/L/1/datasetView.do"
MODEL = "seoul-bus-route-shapes-v1"
ID_PATTERN = re.compile(r"^[0-9]{1,20}$")
SUCCESS_CODES = {"0", "00", "000", "INFO-000"}
MAX_RESPONSE_BYTES = 8 * 1024 * 1024
MAX_POINTS_PER_ROUTE = 50_000
MAX_STOP_OFFSET_METERS = 1_500.0
MIN_NEAR_STOP_RATIO = 0.95
NEAR_STOP_METERS = 500.0


class ShapeApiError(ValueError):
    """A safe, user-displayable route-path API or cache error."""


def route_path_api_status(environ: dict | None = None) -> dict:
    values = os.environ if environ is None else environ
    configured = bool(values.get("SEOUL_BUS_API_KEY", "").strip())
    endpoint = values.get("NIGHTWAY_SEOUL_BUS_ROUTE_PATH_URL", DEFAULT_URL).strip() or DEFAULT_URL
    insecure = urllib.parse.urlsplit(endpoint).scheme.lower() != "https"
    allowed = values.get("NIGHTWAY_ALLOW_INSECURE_BUS_API") == "1"
    if not configured:
        state = "key-missing"
    elif insecure and not allowed:
        state = "insecure-blocked"
    else:
        state = "ready"
    return {
        "state": state,
        "configured": configured,
        "transportSecurity": "http" if insecure else "https",
        "displayOnly": True,
        "usedForRouting": False,
        "sourceUrl": OFFICIAL_SOURCE_URL,
    }


def _text(element: ET.Element, name: str) -> str | None:
    found = element.find(name)
    if found is None or found.text is None:
        return None
    value = found.text.strip()
    return value or None


def _number(value: str | None, label: str) -> float:
    try:
        result = float(value) if value is not None else math.nan
    except ValueError as error:
        raise ShapeApiError(f"노선경로의 {label} 값이 숫자가 아닙니다.") from error
    if not math.isfinite(result):
        raise ShapeApiError(f"노선경로의 {label} 값이 유한한 숫자가 아닙니다.")
    return result


def parse_route_path_xml(payload: bytes, *, route_id: str) -> dict:
    """Parse the provider XML into ordered WGS84 ``[lng, lat]`` points."""
    if not payload or len(payload) > MAX_RESPONSE_BYTES:
        raise ShapeApiError("노선경로 응답 크기가 올바르지 않습니다.")
    try:
        root = ET.fromstring(payload)
    except ET.ParseError as error:
        raise ShapeApiError("노선경로 서버가 올바른 XML을 보내지 않았습니다.") from error

    header = root.find(".//msgHeader")
    if header is None:
        header = root.find(".//header")
    if header is not None:
        code = _text(header, "headerCd") or _text(header, "resultCode")
        message = _text(header, "headerMsg") or _text(header, "resultMsg")
        if code is not None and code not in SUCCESS_CODES:
            raise ShapeApiError(f"노선경로 제공기관 오류 ({code}): {message or '상세 메시지 없음'}")

    items = root.findall(".//itemList") or root.findall(".//item")
    ordered: list[tuple[int, list[float]]] = []
    seen_orders: set[int] = set()
    for item in items:
        order_text = _text(item, "no") or _text(item, "seq")
        try:
            order = int(order_text) if order_text is not None else 0
        except ValueError as error:
            raise ShapeApiError("노선경로의 no 값이 정수가 아닙니다.") from error
        if order <= 0 or order in seen_orders:
            raise ShapeApiError("노선경로의 no 값은 중복 없는 양의 정수여야 합니다.")
        seen_orders.add(order)
        lng = _number(_text(item, "gpsX"), "gpsX")
        lat = _number(_text(item, "gpsY"), "gpsY")
        # Reject schematic/TM coordinates and implausible non-Seoul data.
        if not (125.0 <= lng <= 129.0 and 36.0 <= lat <= 39.0):
            raise ShapeApiError("노선경로 WGS84 좌표가 서울권 범위를 벗어났습니다.")
        ordered.append((order, [lng, lat]))

    if not 2 <= len(ordered) <= MAX_POINTS_PER_ROUTE:
        raise ShapeApiError("노선경로 좌표 수가 안전 범위를 벗어났습니다.")
    ordered.sort(key=lambda item: item[0])
    if [item[0] for item in ordered] != list(range(ordered[0][0], ordered[0][0] + len(ordered))):
        raise ShapeApiError("노선경로 순번이 연속적이지 않습니다.")
    return {
        "routeId": route_id,
        "geometry": [point for _, point in ordered],
    }


def _validated_id(value: object, label: str) -> str:
    if not isinstance(value, str) or not ID_PATTERN.fullmatch(value):
        raise ShapeApiError(f"{label}는 숫자 ID여야 합니다.")
    return value


def fetch_route_path(route_id: str, *, environ: dict | None = None,
                     opener=None, timeout: float = 12.0) -> dict:
    values = os.environ if environ is None else environ
    route_id = _validated_id(route_id, "노선 ID")
    status = route_path_api_status(values)
    if status["state"] == "key-missing":
        raise ShapeApiError("SEOUL_BUS_API_KEY가 설정되지 않았습니다.")
    if status["state"] == "insecure-blocked":
        raise ShapeApiError(
            "공식 예시 주소가 HTTP입니다. 키 전송 위험을 확인한 뒤 "
            "NIGHTWAY_ALLOW_INSECURE_BUS_API=1을 설정하세요."
        )

    endpoint = values.get("NIGHTWAY_SEOUL_BUS_ROUTE_PATH_URL", DEFAULT_URL).strip() or DEFAULT_URL
    key = values["SEOUL_BUS_API_KEY"].strip()
    query = urllib.parse.urlencode({"busRouteId": route_id})
    url = f"{endpoint}?{query}&serviceKey={urllib.parse.quote(key, safe='%')}"
    request = urllib.request.Request(url, headers={"User-Agent": "NightWay/1.0"})
    open_url = opener or urllib.request.urlopen
    try:
        with open_url(request, timeout=timeout) as response:
            length = response.headers.get("Content-Length")
            if length is not None and int(length) > MAX_RESPONSE_BYTES:
                raise ShapeApiError("노선경로 응답이 안전 한도를 넘었습니다.")
            payload = response.read(MAX_RESPONSE_BYTES + 1)
    except ShapeApiError:
        raise
    except (OSError, urllib.error.URLError, ValueError) as error:
        raise ShapeApiError("노선경로 제공기관에 연결하지 못했습니다.") from error
    try:
        return parse_route_path_xml(payload, route_id=route_id)
    except ShapeApiError as error:
        raise ShapeApiError(redact_credentials(error, key)) from error


def haversine_meters(lat1: float, lng1: float, lat2: float, lng2: float) -> float:
    radius = 6_371_000.0
    p1, p2 = math.radians(lat1), math.radians(lat2)
    dp = math.radians(lat2 - lat1)
    dl = math.radians(lng2 - lng1)
    a = math.sin(dp / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dl / 2) ** 2
    return radius * 2 * math.atan2(math.sqrt(a), math.sqrt(1 - a))


def match_stops_to_geometry(stops: list[dict], geometry: list[list[float]]) -> list[dict]:
    """Globally match ordered stops to strictly increasing path points."""
    if len(geometry) < len(stops) or len(stops) < 2:
        raise ShapeApiError("노선경로 좌표가 정류소 순서를 연결하기에 부족합니다.")
    point_count = len(geometry)
    previous = [math.inf] * point_count
    back: list[list[int]] = []

    for stop_index, stop in enumerate(stops):
        current = [math.inf] * point_count
        parents = [-1] * point_count
        best_value = math.inf
        best_index = -1
        first_point = stop_index
        last_point = point_count - (len(stops) - stop_index)
        for point_index in range(first_point, last_point + 1):
            if stop_index == 0:
                base, parent = 0.0, -1
            else:
                candidate_index = point_index - 1
                if previous[candidate_index] < best_value:
                    best_value = previous[candidate_index]
                    best_index = candidate_index
                base, parent = best_value, best_index
            if not math.isfinite(base):
                continue
            lng, lat = geometry[point_index]
            distance = haversine_meters(stop["lat"], stop["lng"], lat, lng)
            current[point_index] = base + distance * distance
            parents[point_index] = parent
        previous = current
        back.append(parents)

    final_index = min(range(point_count), key=previous.__getitem__)
    if not math.isfinite(previous[final_index]):
        raise ShapeApiError("정류소와 노선경로의 순서를 대응하지 못했습니다.")
    indices = [0] * len(stops)
    cursor = final_index
    for stop_index in range(len(stops) - 1, -1, -1):
        indices[stop_index] = cursor
        cursor = back[stop_index][cursor]

    anchors = []
    for stop, point_index in zip(stops, indices):
        lng, lat = geometry[point_index]
        offset = haversine_meters(stop["lat"], stop["lng"], lat, lng)
        anchors.append({
            "stopId": stop["id"],
            "sequence": stop.get("sequence"),
            "geometryIndex": point_index,
            "offsetMeters": round(offset, 1),
        })
    near_ratio = sum(anchor["offsetMeters"] <= NEAR_STOP_METERS for anchor in anchors) / len(anchors)
    if max(anchor["offsetMeters"] for anchor in anchors) > MAX_STOP_OFFSET_METERS:
        raise ShapeApiError("노선경로가 하나 이상의 공식 정류소에서 너무 멉니다.")
    if near_ratio < MIN_NEAR_STOP_RATIO:
        raise ShapeApiError("노선경로와 공식 정류소의 일치율이 안전 기준보다 낮습니다.")
    return anchors


def build_shape_cache(bus_data: dict, *, fetcher=fetch_route_path,
                      generated_at: datetime | None = None) -> dict:
    routes = []
    for route in bus_data.get("routes", []):
        official_id = route.get("officialRouteId") or str(route.get("id", "")).removeprefix("SEOUL_ROUTE_")
        official_id = _validated_id(official_id, "노선 ID")
        fetched = fetcher(official_id)
        geometry = fetched.get("geometry") if isinstance(fetched, dict) else None
        if not isinstance(geometry, list):
            raise ShapeApiError(f"{route.get('name', official_id)} 노선경로가 없습니다.")
        anchors = match_stops_to_geometry(route.get("stops", []), geometry)
        offsets = [anchor["offsetMeters"] for anchor in anchors]
        routes.append({
            "routeId": route["id"],
            "routeName": route.get("name") or route["id"],
            "officialRouteId": official_id,
            "geometry": geometry,
            "stops": anchors,
            "quality": {
                "nearStopRatio": round(sum(value <= NEAR_STOP_METERS for value in offsets) / len(offsets), 4),
                "maxStopOffsetMeters": max(offsets),
                "meanStopOffsetMeters": round(sum(offsets) / len(offsets), 1),
            },
        })
    current = generated_at or datetime.now(timezone.utc)
    if current.utcoffset() is None:
        raise ShapeApiError("생성 시각에는 시간대가 필요합니다.")
    cache = {
        "schemaVersion": 1,
        "model": MODEL,
        "source": "서울시 버스 노선 정보 조회 노선경로목록",
        "sourceUrl": OFFICIAL_SOURCE_URL,
        "sourceDate": bus_data.get("sourceDate"),
        "generatedAt": current.astimezone(timezone.utc).isoformat(timespec="seconds"),
        "displayOnly": True,
        "usedForRouting": False,
        "routes": routes,
    }
    return validate_shape_cache(cache, bus_data)


def validate_shape_cache(cache: dict, bus_data: dict | None = None) -> dict:
    if not isinstance(cache, dict) or cache.get("model") != MODEL:
        raise ShapeApiError("버스 노선형상 캐시 모델이 올바르지 않습니다.")
    if cache.get("displayOnly") is not True or cache.get("usedForRouting") is not False:
        raise ShapeApiError("버스 노선형상 캐시의 사용 범위가 올바르지 않습니다.")
    routes = cache.get("routes")
    if not isinstance(routes, list) or not routes:
        raise ShapeApiError("버스 노선형상 캐시에 노선이 없습니다.")
    expected = {route["id"]: route for route in bus_data.get("routes", [])} if bus_data else None
    seen: set[str] = set()
    for route in routes:
        if not isinstance(route, dict) or not isinstance(route.get("routeId"), str):
            raise ShapeApiError("버스 노선형상 노선 ID가 올바르지 않습니다.")
        route_id = route["routeId"]
        if route_id in seen:
            raise ShapeApiError("버스 노선형상 노선 ID가 중복됩니다.")
        seen.add(route_id)
        geometry = route.get("geometry")
        anchors = route.get("stops")
        if not isinstance(geometry, list) or len(geometry) < 2 or len(geometry) > MAX_POINTS_PER_ROUTE:
            raise ShapeApiError("버스 노선형상 좌표 수가 올바르지 않습니다.")
        for point in geometry:
            if (not isinstance(point, list) or len(point) != 2
                    or type(point[0]) not in (int, float) or type(point[1]) not in (int, float)
                    or not math.isfinite(point[0]) or not math.isfinite(point[1])
                    or not 125.0 <= point[0] <= 129.0 or not 36.0 <= point[1] <= 39.0):
                raise ShapeApiError("버스 노선형상 좌표가 올바르지 않습니다.")
        if not isinstance(anchors, list) or len(anchors) < 2:
            raise ShapeApiError("버스 노선형상 정류소 대응이 없습니다.")
        last = -1
        for anchor in anchors:
            index = anchor.get("geometryIndex") if isinstance(anchor, dict) else None
            if type(index) is not int or not last < index < len(geometry):
                raise ShapeApiError("버스 노선형상 정류소 대응 순서가 올바르지 않습니다.")
            last = index
        if expected is not None:
            official = expected.get(route_id)
            if official is None:
                raise ShapeApiError("현재 버스 스냅샷에 없는 노선형상입니다.")
            official_pairs = [(stop["id"], stop.get("sequence")) for stop in official.get("stops", [])]
            cached_pairs = [(stop.get("stopId"), stop.get("sequence")) for stop in anchors]
            if cached_pairs != official_pairs:
                raise ShapeApiError("노선형상 정류소 순서가 현재 버스 스냅샷과 다릅니다.")
    if expected is not None:
        if seen != set(expected):
            raise ShapeApiError("노선형상 캐시의 노선 집합이 현재 버스 스냅샷과 다릅니다.")
        if cache.get("sourceDate") != bus_data.get("sourceDate"):
            raise ShapeApiError("노선형상 캐시 기준일이 현재 버스 스냅샷과 다릅니다.")
    return cache


def load_shape_cache(path: str | Path, bus_data: dict | None = None) -> dict:
    cache = json.loads(Path(path).read_text(encoding="utf-8"))
    return validate_shape_cache(cache, bus_data)


def route_shape_cache_status(path: str | Path, bus_data: dict,
                             environ: dict | None = None) -> dict:
    api = route_path_api_status(environ)
    cache_path = Path(path)
    if not cache_path.is_file():
        return {"state": "missing", "api": api, "displayOnly": True, "usedForRouting": False}
    try:
        cache = load_shape_cache(cache_path, bus_data)
    except (OSError, json.JSONDecodeError, ShapeApiError):
        return {"state": "invalid", "api": api, "displayOnly": True, "usedForRouting": False}
    return {
        "state": "ready",
        "api": api,
        "routes": len(cache["routes"]),
        "sourceDate": cache.get("sourceDate"),
        "generatedAt": cache.get("generatedAt"),
        "displayOnly": True,
        "usedForRouting": False,
        "sourceUrl": cache.get("sourceUrl"),
    }


def bus_step_geometry(step: dict, cache: dict) -> list[list[float]] | None:
    """Return one adjacent bus segment as Folium ``[lat, lng]`` points."""
    if step.get("mode") != "버스":
        return None
    route = next((item for item in cache.get("routes", []) if item.get("routeId") == step.get("routeId")), None)
    if route is None:
        return None
    anchors = route["stops"]
    for index in range(len(anchors) - 1):
        if anchors[index].get("stopId") == step.get("from") and anchors[index + 1].get("stopId") == step.get("to"):
            start = anchors[index]["geometryIndex"]
            end = anchors[index + 1]["geometryIndex"]
            return [[lat, lng] for lng, lat in route["geometry"][start:end + 1]]
    return None
