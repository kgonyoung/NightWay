"""Build a validated, reproducible edge-routing cache from OSRM services.

The C++ search never calls a network service. This script performs the external
request once, validates the result, and atomically publishes routed_edges.json.
"""
from __future__ import annotations

import argparse
from datetime import datetime, timezone
import json
import math
import os
from pathlib import Path
import tempfile
import time

import requests


PROFILE = {"walk": "foot", "bike": "bike", "taxi": "driving"}
ENDPOINT_ENV = {
    "walk": "NIGHTWAY_OSRM_FOOT_URL",
    "bike": "NIGHTWAY_OSRM_BIKE_URL",
    "taxi": "NIGHTWAY_OSRM_CAR_URL",
}
DEFAULT_ENDPOINT = {
    "walk": "https://routing.openstreetmap.de/routed-foot",
    "bike": "https://routing.openstreetmap.de/routed-bike",
    "taxi": "https://routing.openstreetmap.de/routed-car",
}
MANUAL_NODES = {
    "nbus_stop": {"lat": 37.5383, "lng": 127.0819},
}


def coordinate(value, bound, field):
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ValueError(f"{field}: 숫자 좌표가 필요합니다.")
    value = float(value)
    if not math.isfinite(value) or abs(value) > bound:
        raise ValueError(f"{field}: 좌표 범위를 벗어났습니다.")
    return value


def load_bus_nodes(path):
    data = json.loads(Path(path).read_text(encoding="utf-8"))
    routes = data.get("routes")
    if not isinstance(routes, list):
        raise ValueError("nightbus.routes: 배열이 필요합니다.")
    nodes = {}
    for route in routes:
        if not isinstance(route, dict) or not isinstance(route.get("stops"), list):
            raise ValueError("nightbus route/stops 형식이 올바르지 않습니다.")
        for stop in route["stops"]:
            if not isinstance(stop, dict) or not isinstance(stop.get("id"), str) or not stop["id"].strip():
                raise ValueError("nightbus stop.id: 문자열이 필요합니다.")
            node = {
                "lat": coordinate(stop.get("lat"), 90, "stop.lat"),
                "lng": coordinate(stop.get("lng"), 180, "stop.lng"),
            }
            previous = nodes.get(stop["id"])
            if previous and previous != node:
                raise ValueError(f"정류소 {stop['id']}의 좌표가 서로 다릅니다.")
            nodes[stop["id"]] = node
    return nodes


def load_routing_nodes(nightbus_path, bikes_path=None):
    nodes = load_bus_nodes(nightbus_path)
    for node_id, node in MANUAL_NODES.items():
        if node_id in nodes:
            raise ValueError(f"수동 노드 {node_id}가 버스 정류소와 충돌합니다.")
        nodes[node_id] = dict(node)
    if bikes_path is None:
        return nodes
    data = json.loads(Path(bikes_path).read_text(encoding="utf-8"))
    stations = data.get("stations")
    if not isinstance(stations, list):
        raise ValueError("bike_stations.stations: 배열이 필요합니다.")
    for station in stations:
        if (not isinstance(station, dict) or not isinstance(station.get("id"), str)
                or not station["id"].strip()):
            raise ValueError("bike station.id: 문자열이 필요합니다.")
        station_id = station["id"]
        if station_id in nodes:
            raise ValueError(f"대여소 {station_id}가 기존 노드와 충돌합니다.")
        nodes[station_id] = {
            "lat": coordinate(station.get("lat"), 90, "bike station.lat"),
            "lng": coordinate(station.get("lng"), 180, "bike station.lng"),
        }
    return nodes


def load_requests(path, nodes):
    data = json.loads(Path(path).read_text(encoding="utf-8"))
    if data.get("schemaVersion") != 1 or not isinstance(data.get("requests"), list):
        raise ValueError("routing request schemaVersion/requests 형식이 올바르지 않습니다.")
    result, seen = [], set()
    for item in data["requests"]:
        if not isinstance(item, dict):
            raise ValueError("routing request: 객체가 필요합니다.")
        start, end, mode = item.get("from"), item.get("to"), item.get("mode")
        if not isinstance(start, str) or not start.strip() or not isinstance(end, str) or not end.strip():
            raise ValueError("routing request from/to: 문자열이 필요합니다.")
        if mode not in PROFILE:
            raise ValueError("routing request mode: walk, bike, taxi 중 하나가 필요합니다.")
        if start not in nodes or end not in nodes or start == end:
            raise ValueError(f"routing request node: {start} -> {end}를 확인하세요.")
        key = (start, end, mode)
        if key in seen:
            raise ValueError(f"중복 routing request: {start} -> {end} ({mode})")
        seen.add(key)
        result.append({"from": start, "to": end, "mode": mode})
    if not result:
        raise ValueError("routing request가 비어 있습니다.")
    return result


def endpoint_for(mode):
    value = os.environ.get(ENDPOINT_ENV[mode]) or DEFAULT_ENDPOINT.get(mode)
    if not value:
        raise ValueError(f"{ENDPOINT_ENV[mode]} 환경변수가 필요합니다.")
    return value.rstrip("/")


def fetch_route(session, request_item, nodes, timeout=15, *, endpoint=None, snap_radius=None):
    start, end, mode = request_item["from"], request_item["to"], request_item["mode"]
    a, b = nodes[start], nodes[end]
    profile = PROFILE[mode]
    url = (f"{endpoint or endpoint_for(mode)}/route/v1/{profile}/"
           f"{a['lng']},{a['lat']};{b['lng']},{b['lat']}")
    params = {"overview": "full", "geometries": "geojson", "steps": "false"}
    if snap_radius is not None:
        params["radiuses"] = f"{snap_radius};{snap_radius}"
    try:
        response = session.get(
            url,
            params=params,
            timeout=timeout,
            headers={"User-Agent": "NightWay academic prototype/1.0"},
        )
        response.raise_for_status()
        payload = response.json()
    except (requests.RequestException, ValueError) as exc:
        raise RuntimeError(f"라우팅 요청 실패: {start} -> {end} ({mode})") from exc
    if not isinstance(payload, dict) or payload.get("code") != "Ok":
        raise ValueError(f"라우팅 결과 없음: {start} -> {end} ({mode})")
    routes = payload.get("routes")
    if not isinstance(routes, list) or not routes or not isinstance(routes[0], dict):
        raise ValueError("라우팅 routes 형식이 올바르지 않습니다.")
    route = routes[0]
    distance = route.get("distance")
    duration = route.get("duration")
    geometry = route.get("geometry")
    if (isinstance(distance, bool) or not isinstance(distance, (int, float))
            or not math.isfinite(distance) or distance <= 0):
        raise ValueError("라우팅 distance가 올바르지 않습니다.")
    if (isinstance(duration, bool) or not isinstance(duration, (int, float))
            or not math.isfinite(duration) or duration <= 0):
        raise ValueError("라우팅 duration이 올바르지 않습니다.")
    if not isinstance(geometry, dict) or geometry.get("type") != "LineString":
        raise ValueError("라우팅 geometry가 GeoJSON LineString이 아닙니다.")
    coordinates = geometry.get("coordinates")
    if not isinstance(coordinates, list) or len(coordinates) < 2:
        raise ValueError("라우팅 geometry 좌표가 부족합니다.")
    clean_geometry = []
    for point in coordinates:
        if not isinstance(point, list) or len(point) != 2:
            raise ValueError("라우팅 geometry 좌표 형식이 올바르지 않습니다.")
        clean_geometry.append([
            coordinate(point[0], 180, "geometry.lng"),
            coordinate(point[1], 90, "geometry.lat"),
        ])
    return {
        "from": start,
        "to": end,
        "mode": mode,
        "profile": profile,
        "fromLat": a["lat"],
        "fromLng": a["lng"],
        "toLat": b["lat"],
        "toLng": b["lng"],
        "distanceMeters": float(distance),
        "durationSeconds": float(duration),
        "geometry": clean_geometry,
    }


def build_cache(requests_path, nightbus_path, output_path, session=requests,
                bikes_path=None, request_interval=0.0):
    nodes = load_routing_nodes(nightbus_path, bikes_path)
    requested = load_requests(requests_path, nodes)
    edges = []
    for index, item in enumerate(requested):
        if index and request_interval > 0:
            time.sleep(request_interval)
        edges.append(fetch_route(session, item, nodes))
    payload = {
        "schemaVersion": 1,
        "provider": "osrm",
        "generatedAt": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "edges": edges,
    }
    destination = Path(output_path)
    destination.parent.mkdir(parents=True, exist_ok=True)
    temporary = None
    try:
        with tempfile.NamedTemporaryFile(
            "w", encoding="utf-8", dir=destination.parent,
            prefix=destination.name + ".", suffix=".tmp", delete=False,
        ) as handle:
            temporary = Path(handle.name)
            json.dump(payload, handle, ensure_ascii=False, indent=2)
            handle.write("\n")
        os.replace(temporary, destination)
    except Exception:
        if temporary:
            try: temporary.unlink(missing_ok=True)
            except OSError: pass
        raise
    return payload


def main():
    parser = argparse.ArgumentParser(description="OSRM 실제 경로 캐시 생성")
    parser.add_argument("--requests", default="data/routing_requests.json")
    parser.add_argument("--nightbus", default="data/nightbus.json")
    parser.add_argument("--bikes", default="data/bike_stations.json")
    parser.add_argument("--output", default="data/routed_edges.json")
    args = parser.parse_args()
    # Public FOSSGIS routing policy: at most one request per second.
    payload = build_cache(args.requests, args.nightbus, args.output,
                          bikes_path=args.bikes, request_interval=1.05)
    print(f"실제 경로 캐시 저장: {args.output} | 간선 {len(payload['edges'])}개")
    for edge in payload["edges"]:
        print(f"  {edge['from']} -> {edge['to']} ({edge['mode']}) "
              f"{edge['distanceMeters']/1000:.2f}km, {edge['durationSeconds']/60:.1f}분")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
