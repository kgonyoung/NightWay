from __future__ import annotations

import copy
import json
import math
import os
import platform
import re
import shutil
import subprocess
import sys
import threading
import time
import uuid
from datetime import date, datetime, timezone
from functools import lru_cache
from pathlib import Path

from flask import Flask, abort, jsonify, render_template_string, request, send_from_directory
from werkzeug.exceptions import RequestEntityTooLarge
from bus_arrival import ArrivalApiError, arrival_api_status, fetch_arrivals
from bus_route_shapes import route_shape_cache_status
from data_validation import array, count, location, record, text, validate_bus
from kakao_map import SDK_PLACEHOLDER, render_kakao_map
from result_validation import validate_results
from road_routing import add_display_geometry, lookup_road
from secret_redaction import redact_credentials
from service_window_validation import validate_service_windows


ROOT = Path(__file__).resolve().parents[1]
DATA_DIR = ROOT / "data"
OUTPUT_DIR = ROOT / "output"
ROUTES_DIR = OUTPUT_DIR / "routes"
ROUTES_ARCHIVE_DIR = OUTPUT_DIR / "routes_archive"
ROUTE_ID_PATTERN = re.compile(r"^[0-9a-f]{32}$")
PENDING_ROUTE_PATTERN = re.compile(r"^\.pending-[0-9a-f]{32}$")
MAX_CPP_INT = 2_147_483_647
HOME_NODE_ID = "NIGHTWAY_HOME"
GOYANG_PLACE_PREFIX = "GOYANG_PLACE_"
MAP_FILENAMES = {"schematic": "map.html", "online": "map_online.html", "kakao": "map_kakao.html"}
TRIP_CACHE_FILENAME = "road-edges.json"
ARRIVAL_CACHE_TTL_SECONDS = 20
ARRIVAL_CACHE_MAX_ENTRIES = 256
MAX_API_BODY_BYTES = 64 * 1024

app = Flask(__name__)
app.config["MAX_CONTENT_LENGTH"] = MAX_API_BODY_BYTES
_arrival_cache: dict[tuple[str, str, int], tuple[float, dict]] = {}
_arrival_cache_lock = threading.Lock()


def active_bus_path() -> Path:
    configured = os.environ.get("NIGHTWAY_BUS_DATA")
    if configured:
        path = Path(configured)
        return path if path.is_absolute() else ROOT / path
    return DATA_DIR / "nightbus_official.json"


def active_bus_shape_path() -> Path:
    configured = os.environ.get("NIGHTWAY_BUS_SHAPE_CACHE")
    if configured:
        path = Path(configured)
        return path if path.is_absolute() else ROOT / path
    return DATA_DIR / "bus_route_shapes.json"


def kakao_maps_key() -> str:
    name = "NIGHTWAY_KAKAO_MAP_JS_KEY"
    key = os.environ.get(name)
    if key is None:
        key = ""
        try:
            for line in (ROOT / ".env").read_text(encoding="utf-8-sig").splitlines():
                setting, _, value = line.partition("=")
                if setting.strip() == name:
                    key = value
                    break
        except (OSError, UnicodeError):
            pass
    key = key.strip()
    return key if re.fullmatch(r"[A-Za-z0-9_-]{1,128}", key) else ""


def kakao_map_response(markup: str, key: str):
    # Kakao validates the registered web origin from the SDK request's Referer.
    sdk = f"https://dapi.kakao.com/v2/maps/sdk.js?appkey={key}&amp;autoload=false"
    response = app.response_class(markup.replace(SDK_PLACEHOLDER, f'data-sdk="{sdk}"', 1), mimetype="text/html")
    response.headers["Referrer-Policy"] = "origin"
    response.headers["X-Frame-Options"] = "SAMEORIGIN"
    response.headers["Content-Security-Policy"] = "frame-ancestors 'self'"
    return response


@app.after_request
def add_no_cache_headers(response):
    response.headers["Cache-Control"] = "no-store, no-cache, must-revalidate, max-age=0"
    response.headers["Pragma"] = "no-cache"
    response.headers["Expires"] = "0"
    response.headers["X-Content-Type-Options"] = "nosniff"
    response.headers.setdefault("X-Frame-Options", "DENY")
    response.headers.setdefault("Referrer-Policy", "no-referrer")
    response.headers["Permissions-Policy"] = "camera=(), microphone=(), geolocation=()"
    return response


@app.errorhandler(RequestEntityTooLarge)
def request_too_large(_error):
    return json_error(f"요청 본문은 {MAX_API_BODY_BYTES // 1024}KB 이하여야 합니다.", 413)


def load_nodes() -> list[dict]:
    nodes: dict[str, dict] = {}

    def adjacent_physical_stop(stops: list[dict], start: int, direction: int) -> dict | None:
        index = start + direction
        while 0 <= index < len(stops):
            if "(가상)" not in stops[index]["name"]:
                return stops[index]
            index += direction
        return None

    nightbus = validate_bus(json.loads(active_bus_path().read_text(encoding="utf-8")))
    for route in nightbus.get("routes", []):
        route_name = route.get("name") or route["id"]
        stops = route.get("stops", [])
        for index, stop in enumerate(stops):
            # Seoul's official snapshot includes a handful of records literally named
            # "(가상)". They keep route ordering intact but are not useful pickup choices.
            if "(가상)" in stop["name"]:
                continue
            previous_stop = adjacent_physical_stop(stops, index, -1)
            next_stop = adjacent_physical_stop(stops, index, 1)
            service = {
                "routeName": route_name,
                "officialRouteId": route.get("officialRouteId") or route["id"].removeprefix("SEOUL_ROUTE_"),
                "sequence": stop.get("sequence", index + 1),
                "previousStopName": previous_stop["name"] if previous_stop else None,
                "nextStopName": next_stop["name"] if next_stop else None,
            }
            existing = nodes.get(stop["id"])
            if existing is not None:
                if route_name not in existing["routes"]:
                    existing["routes"].append(route_name)
                if not any(
                    item["routeName"] == service["routeName"] and item["sequence"] == service["sequence"]
                    for item in existing["services"]
                ):
                    existing["services"].append(service)
                continue
            nodes[stop["id"]] = {
                "id": stop["id"], "name": stop["name"],
                "lat": stop["lat"], "lng": stop["lng"],
                "officialStopId": stop.get("officialStopId") or stop["id"].removeprefix("SEOUL_STOP_"),
                "type": "심야버스", "routes": [route_name], "services": [service],
            }

    for node in nodes.values():
        node["routes"].sort()
        node["services"].sort(key=lambda item: (item["routeName"], item["sequence"]))
    return sorted(nodes.values(), key=lambda item: (item["type"], item["id"]))


def load_search_nodes() -> list[dict]:
    nodes = load_nodes()
    ids = {node["id"] for node in nodes}
    source = DATA_DIR / "goyang_places.json"
    data = record(json.loads(source.read_text(encoding="utf-8")), "goyang_places")
    if count(data.get("schemaVersion"), "places.schemaVersion") != 1:
        raise ValueError("고양 장소 자료 형식이 올바르지 않습니다.")
    places = []
    for item in array(data.get("places"), "places"):
        location(item, "place")
        text(item.get("area"), "place.area")
        if not item["id"].startswith(GOYANG_PLACE_PREFIX) or item["id"] in ids:
            raise ValueError("잘못되었거나 중복된 고양 장소 ID")
        ids.add(item["id"])
        places.append({**item, "type": "장소"})
    return nodes + places


def wsl_nightway_command(executable: str) -> list[str]:
    command = ["wsl"]
    forwarded = []
    for name in ("NIGHTWAY_ROUTING_CACHE", "NIGHTWAY_ROUTING_STRICT", "NIGHTWAY_BUS_DATA"):
        value = os.environ.get(name)
        if value:
            forwarded.append(f"{name}={value}")
    if forwarded:
        command.extend(["env", *forwarded])
    command.append(executable)
    return command


def nightway_command() -> list[str]:
    backend = os.environ.get("NIGHTWAY_BACKEND", "auto")
    if backend == "wsl":
        return wsl_nightway_command("./build/nightway")
    if backend not in ("auto", "native"):
        raise OSError("NIGHTWAY_BACKEND must be auto, native or wsl")
    if platform.system() == "Windows":
        # Prefer the normal CMake Windows build over old WSL check binaries.
        for local_path in ("build/nightway.exe", "build/Release/nightway.exe", "build/Debug/nightway.exe"):
            executable = ROOT / local_path
            if executable.is_file():
                return [str(executable)]
    if backend == "native" and platform.system() == "Windows":
        raise OSError("Native NightWay executable is missing")
    candidates = [
        ("build/nightway", "./build/nightway"),
        ("build/nightway_check", "./build/nightway_check"),
        ("nightway", "./nightway"),
    ]
    for local_path, command_path in candidates:
        if (ROOT / local_path).exists():
            if platform.system() == "Windows":
                return wsl_nightway_command(command_path)
            return [command_path]

    if platform.system() == "Windows":
        return wsl_nightway_command("./build/nightway")
    return ["./build/nightway"]


def backend_status() -> dict:
    """Check launch readiness without executing the routing engine."""
    configured = os.environ.get("NIGHTWAY_BACKEND", "auto")
    try:
        command = nightway_command()
    except OSError as error:
        return {"state": "invalid-config", "configured": configured, "message": str(error)}
    if not command:
        return {"state": "missing-binary", "configured": configured, "message": "탐색 실행 명령이 비어 있습니다."}
    if command[0] == "wsl":
        if shutil.which("wsl") is None:
            return {"state": "missing-runtime", "configured": configured, "kind": "wsl", "message": "WSL 실행기를 찾지 못했습니다."}
        executable = command[-1]
        host_path = ROOT / executable.removeprefix("./")
        if not host_path.is_file():
            return {"state": "missing-binary", "configured": configured, "kind": "wsl", "message": "WSL NightWay 실행 파일이 없습니다."}
        return {"state": "ready", "configured": configured, "kind": "wsl", "executable": executable.removeprefix("./")}
    executable = Path(command[0])
    if not executable.is_absolute():
        executable = ROOT / executable
    if not executable.is_file() and shutil.which(command[0]) is None:
        return {"state": "missing-binary", "configured": configured, "kind": "native", "message": "NightWay 실행 파일이 없습니다."}
    if platform.system() == "Windows" and executable.suffix.lower() == ".exe":
        # A stale MinGW build can exist while still being impossible to launch
        # because its runtime DLLs are missing. Probe with an intentionally
        # invalid CLI shape: a healthy NightWay binary exits with usage code 1
        # without entering the interactive prompt or touching result files.
        try:
            probe = subprocess.run(
                [str(executable), "__nightway_preflight__"],
                cwd=ROOT,
                input="",
                text=True,
                encoding="utf-8",
                errors="replace",
                capture_output=True,
                timeout=5,
            )
        except (OSError, subprocess.TimeoutExpired):
            return {
                "state": "missing-runtime",
                "configured": configured,
                "kind": "native",
                "message": "Native NightWay 실행 파일을 시작할 수 없습니다. 런타임 DLL 또는 빌드를 확인하세요.",
            }
        if probe.returncode != 1:
            return {
                "state": "missing-runtime",
                "configured": configured,
                "kind": "native",
                "message": "Native NightWay 실행 파일을 시작할 수 없습니다. 런타임 DLL 또는 빌드를 확인하세요.",
            }
    return {"state": "ready", "configured": configured, "kind": "native", "executable": executable.name}


def source_age_days(value: object, today: date | None = None) -> int | None:
    if not isinstance(value, str):
        return None
    try:
        source_date = date.fromisoformat(value)
    except ValueError:
        return None
    current = today or datetime.now().astimezone().date()
    return (current - source_date).days


def fnv1a64(value: bytes) -> str:
    fingerprint = 14_695_981_039_346_656_037
    for byte in value:
        fingerprint ^= byte
        fingerprint = (fingerprint * 1_099_511_628_211) & 0xFFFFFFFFFFFFFFFF
    return f"{fingerprint:016x}"


def bus_snapshot_identity(path: Path | None = None) -> dict:
    source_path = path or active_bus_path()
    raw = source_path.read_bytes()
    data = validate_bus(json.loads(raw.decode("utf-8")))
    routes = data.get("routes", [])
    return {
        "kind": "official-bus-route-stops",
        "sourceDate": data.get("sourceDate"),
        "fingerprint": fnv1a64(raw),
        "routes": len(routes),
        "stopOccurrences": sum(len(route.get("stops", [])) for route in routes),
    }


def route_snapshot_compatibility(data: dict) -> dict:
    current = bus_snapshot_identity()
    saved = data.get("sourceSnapshot") if isinstance(data, dict) else None
    if not isinstance(saved, dict):
        return {
            "state": "unverified",
            "savedSourceDate": None,
            "currentSourceDate": current.get("sourceDate"),
        }
    return {
        "state": "current" if saved.get("fingerprint") == current["fingerprint"] else "stale",
        "savedSourceDate": saved.get("sourceDate"),
        "currentSourceDate": current.get("sourceDate"),
    }


def run_nightway(
    start: str,
    end: str,
    budget: int,
    max_walk: int,
    output_path: str = "output/results.json",
    home: tuple[float, float] | None = None,
    *,
    multimodal: bool = False,
    road_cache: str = "-",
    allow_bike: bool = True,
) -> subprocess.CompletedProcess:
    arguments=[start,end,str(budget),str(max_walk),output_path]
    if home is not None:
        arguments.extend(["--home", str(home[0]), str(home[1])])
    if multimodal:
        arguments.extend(["--compare-modes" if allow_bike else "--compare-modes-without-bike", road_cache])
    return subprocess.run(
        nightway_command() + arguments,
        cwd=ROOT,
        text=True,
        encoding="utf-8",
        errors="replace",
        capture_output=True,
        timeout=30,
    )


def run_visualize(
    results_path: Path,
    map_path: Path,
    chart_path: Path,
    map_style: str = "online",
    *,
    display_data: dict | None = None,
) -> subprocess.CompletedProcess:
    return subprocess.run(
        [
            sys.executable,
            "scripts/visualize.py",
            "--input",
            "-" if display_data is not None else str(results_path),
            "--map-output",
            str(map_path),
            "--chart-output",
            str(chart_path),
            "--map-style",
            map_style,
        ],
        cwd=ROOT,
        text=True,
        encoding="utf-8",
        errors="replace",
        capture_output=True,
        input=json.dumps(display_data) if display_data is not None else None,
        timeout=120,
    )


def json_error(message: str, status: int):
    return jsonify({"ok": False, "error": message}), status


def json_object_payload():
    payload = request.get_json(silent=True)
    if not isinstance(payload, dict):
        return None, json_error("JSON 객체 형식의 요청 본문이 필요합니다.", 400)
    return payload, None


def parse_text_field(payload: dict, key: str, label: str):
    value = payload.get(key)
    if not isinstance(value, str) or not value.strip():
        return None, f"{label}은(는) 비어 있지 않은 문자열이어야 합니다."
    return value.strip(), None


def parse_nonnegative_int(payload: dict, key: str, label: str, default: int):
    value = payload.get(key, default)
    if isinstance(value, bool):
        return None, f"{label}은(는) 0 이상의 정수여야 합니다."

    if isinstance(value, int):
        parsed = value
    elif isinstance(value, float) and math.isfinite(value) and value.is_integer():
        parsed = int(value)
    else:
        return None, f"{label}은(는) 0 이상의 정수여야 합니다."

    if parsed < 0 or parsed > MAX_CPP_INT:
        return None, f"{label}은(는) 0 이상 {MAX_CPP_INT:,} 이하여야 합니다."
    return parsed, None


def route_directory(route_id: object) -> Path | None:
    if not isinstance(route_id, str) or not ROUTE_ID_PATTERN.fullmatch(route_id):
        return None
    return ROUTES_DIR / route_id


def archived_route_directory(route_id: object) -> Path | None:
    if not isinstance(route_id, str) or not ROUTE_ID_PATTERN.fullmatch(route_id):
        return None
    return ROUTES_ARCHIVE_DIR / route_id


def cleanup_pending_route(directory: Path) -> None:
    """Remove only the known files from a route directory created by this request."""
    try:
        if directory.parent != ROUTES_DIR or not PENDING_ROUTE_PATTERN.fullmatch(directory.name):
            return
        if not directory.is_dir() or directory.is_symlink():
            return
        entries = list(directory.iterdir())
        if any(entry.name not in {"results.json", TRIP_CACHE_FILENAME}
               or not entry.is_file() or entry.is_symlink() for entry in entries):
            return
        for entry in entries:
            entry.unlink()
        directory.rmdir()
    except OSError:
        # A failed cleanup must not replace the original routing error. The
        # read-only artifact audit will report any unexpected leftover.
        return


def result_output_argument(results_path: Path) -> str:
    try:
        return results_path.relative_to(ROOT).as_posix()
    except ValueError:
        # Tests and alternate deployments may place artifacts outside ROOT.
        return str(results_path)


def live_road_lookup_enabled() -> bool:
    return not app.testing and os.environ.get("NIGHTWAY_LIVE_ROADS", "1") == "1"


def trip_road_data(start: str, end: str) -> dict:
    path = DATA_DIR / "nightway_trip_routes.json"
    cached = json.loads(path.read_text(encoding="utf-8")) if path.is_file() else {
        "schemaVersion": 1, "provider": "osrm", "generatedAt": datetime.now(timezone.utc).isoformat(), "edges": [],
    }
    cached["edges"] = [edge for edge in cached["edges"] if (
        (edge.get("tripStart", edge["from"]), edge.get("tripEnd", edge["to"])) == (start, end)
        or (edge.get("transfer") is True and (edge["from"] == start or edge["to"] == end))
    )]
    return cached


def transfer_taxi_pairs(start: str, end: str, nodes: dict) -> list[tuple[str, str]]:
    a, b = nodes[start], nodes[end]
    stops = [node for node in nodes.values() if node["id"].startswith("SEOUL_STOP_")
             and node["id"] not in (start, end) and "(가상)" not in node["name"]]
    if not stops:
        return []

    def nearest(ratio):
        lat = a["lat"] + (b["lat"] - a["lat"]) * ratio
        lng = a["lng"] + (b["lng"] - a["lng"]) * ratio
        return min(stops, key=lambda n: (math.hypot((n["lat"] - lat) * 111, (n["lng"] - lng) * 88), n["id"]))["id"]

    return [(start, nearest(0.33)), (nearest(0.67), end)]


def trip_road_cache(directory: Path, start: str, end: str, nodes: dict, max_walk: int, allow_bike: bool) -> str:
    cached = trip_road_data(start, end)
    edges = [edge for edge in cached["edges"] if allow_bike or edge["mode"] != "bike"]
    if live_road_lookup_enabled() and start != end and end in nodes:
        existing = {(edge["mode"], edge["from"], edge["to"]) for edge in edges}
        plan = [("taxi", start, end)]
        a, b = nodes[start], nodes[end]
        distance_km = math.hypot((a["lat"] - b["lat"]) * 111, (a["lng"] - b["lng"]) * 88)
        if 0 < distance_km <= max_walk * .12:
            plan.append(("walk", start, end))
        # Avoid adding several lookups to an already verified transfer corridor.
        if distance_km >= 4 and not any(edge.get("transfer") for edge in edges):
            plan.extend(("taxi", origin, destination) for origin, destination in transfer_taxi_pairs(start, end, nodes))
        deadline = time.monotonic() + 6
        for mode, origin, destination in plan:
            if (mode, origin, destination) in existing:
                continue
            a, b = nodes[origin], nodes[destination]
            edge = lookup_road(mode, origin, destination, (a["lat"], a["lng"]), (b["lat"], b["lng"]),
                               deadline=deadline)
            if not edge:
                continue
            edges.append(edge)
            cached["generatedAt"] = datetime.now(timezone.utc).isoformat(timespec="seconds")
    if not edges:
        return "-"
    scoped = directory / TRIP_CACHE_FILENAME
    scoped.write_text(json.dumps({**cached, "edges": edges}), encoding="utf-8")
    return result_output_argument(scoped)


def load_service_windows() -> dict:
    official_path = DATA_DIR / "nightbus_official.json"
    bus_data = validate_bus(json.loads(official_path.read_text(encoding="utf-8")))
    data = json.loads((DATA_DIR / "nightbus_service_windows.json").read_text(encoding="utf-8"))
    return validate_service_windows(data, bus_data)


def attach_service_advisories(data: dict) -> None:
    """Attach only advisory records used by the returned route candidates."""
    # Runtime capability only; the API key itself never enters the response.
    data["liveArrivalStatus"] = arrival_api_status()
    try:
        windows = load_service_windows()
    except (OSError, json.JSONDecodeError, KeyError, TypeError, ValueError):
        return
    route_ids = {
        step.get("routeId")
        for path in [*data.get("paths", []), *data.get("paretoPaths", [])]
        for step in path.get("steps", [])
        if isinstance(step, dict) and isinstance(step.get("routeId"), str)
    }
    services = [service for service in windows["services"] if service["routeId"] in route_ids]
    if services:
        data["officialServiceWindows"] = {
            "model": windows["model"],
            "source": windows["source"],
            "sourceUrl": windows["sourceUrl"],
            "sourceUpdatedAt": windows["sourceUpdatedAt"],
            "advisoryOnly": True,
            "directionSpecific": False,
            "exactDepartures": False,
            "note": windows["note"],
            "services": services,
        }


def data_status() -> dict:
    bus_path = active_bus_path()
    bus_data = validate_bus(json.loads(bus_path.read_text(encoding="utf-8")))
    routes = bus_data.get("routes", [])
    source_age = source_age_days(bus_data.get("sourceDate"))
    service_windows = {"state": "missing"}
    if (DATA_DIR / "nightbus_service_windows.json").is_file():
        try:
            windows = load_service_windows()
            service_windows = {
                "state": "ready",
                "routes": len(windows["services"]),
                "sourceUpdatedAt": windows["sourceUpdatedAt"],
                "advisoryOnly": True,
            }
        except (OSError, json.JSONDecodeError, KeyError, TypeError, ValueError):
            service_windows = {"state": "invalid"}
    return {
        "bus": {
            "routes": len(routes),
            "stops": sum(len(route.get("stops", [])) for route in routes),
            "model": bus_data.get("model") or "official-route-stops",
            "sourceDate": bus_data.get("sourceDate"),
            "sourceAgeDays": source_age,
            "importedAt": bus_data.get("importedAt"),
            "source": bus_data.get("source"),
            "serviceWindows": service_windows,
            "liveArrivals": arrival_api_status(),
            "routeShapes": route_shape_cache_status(active_bus_shape_path(), bus_data),
        },
        "backend": backend_status(),
        "generatedAt": datetime.now(timezone.utc).isoformat(timespec="seconds"),
    }


def health_status(status: dict) -> tuple[dict, int]:
    """Build a small, credential-free readiness response for operators."""
    backend = status.get("backend") if isinstance(status, dict) else None
    bus = status.get("bus") if isinstance(status, dict) else None
    backend = backend if isinstance(backend, dict) else {}
    bus = bus if isinstance(bus, dict) else {}
    routes = bus.get("routes")
    stops = bus.get("stops")
    bus_ready = type(routes) is int and routes > 0 and type(stops) is int and stops > 0
    ready = backend.get("state") == "ready" and bus_ready
    service_windows = bus.get("serviceWindows") if isinstance(bus.get("serviceWindows"), dict) else {}
    route_shapes = bus.get("routeShapes") if isinstance(bus.get("routeShapes"), dict) else {}
    live_arrivals = bus.get("liveArrivals") if isinstance(bus.get("liveArrivals"), dict) else {}
    payload = {
        "schemaVersion": 1,
        "ok": ready,
        "status": "ready" if ready else "unavailable",
        "generatedAt": status.get("generatedAt") if isinstance(status, dict) else None,
        "checks": {
            "backend": {
                "state": backend.get("state", "unknown"),
                "kind": backend.get("kind"),
            },
            "busSnapshot": {
                "state": "ready" if bus_ready else "unavailable",
                "routes": routes if type(routes) is int else 0,
                "stops": stops if type(stops) is int else 0,
                "sourceDate": bus.get("sourceDate"),
                "sourceAgeDays": bus.get("sourceAgeDays"),
            },
            "optional": {
                "serviceWindows": service_windows.get("state", "missing"),
                "routeShapes": route_shapes.get("state", "missing"),
                "liveArrivals": live_arrivals.get("state", "key-missing"),
            },
        },
    }
    return payload, 200 if ready else 503


@app.get("/")
def index():
    return render_template_string(INDEX_HTML, kakao_enabled=bool(kakao_maps_key()))


def matching_nodes(nodes: list[dict], keyword: str) -> list[dict]:
    term = "".join(keyword.casefold().split())
    if not term:
        return nodes

    def match_rank(node):
        name = "".join(node["name"].casefold().split())
        if name == term or node.get("officialStopId") == keyword or node["id"].casefold() == term:
            return 0
        if name.startswith(term):
            return 1
        if term in name:
            return 2
        if any(term in "".join(value.casefold().split())
               for value in (node["id"], node["type"], node.get("area", ""), *node.get("routes", []))):
            return 3
        return 4

    matches = [(match_rank(node), node) for node in nodes]
    return [node for rank, node in sorted(matches, key=lambda item: item[0]) if rank < 4]


@app.get("/api/nodes")
def api_nodes():
    keyword = request.args.get("q", "").strip()
    try:
        nodes = load_search_nodes()
    except (OSError, json.JSONDecodeError, KeyError, TypeError, ValueError):
        return json_error("노드 데이터를 불러오지 못했습니다.", 500)
    return jsonify(matching_nodes(nodes, keyword)[:50])


@app.get("/stops")
def stop_directory():
    keyword = request.args.get("q", "").strip()
    try:
        nodes = load_search_nodes()
    except (OSError, json.JSONDecodeError, KeyError, TypeError, ValueError):
        return "장소 목록을 불러오지 못했습니다.", 500
    by_name = sorted(nodes, key=lambda node: (node["name"], node["id"]))
    place_count = sum(node["type"] == "장소" for node in nodes)
    return render_template_string(
        STOP_DIRECTORY_HTML, stops=matching_nodes(by_name, keyword), keyword=keyword,
        stops_count=len(nodes) - place_count, place_count=place_count,
        lines=sorted({line for node in nodes for line in node.get("routes", [])}),
    )


@lru_cache(maxsize=1)
def overview_map_markup():
    from visualize import render_overview_map

    return render_overview_map()


@app.get("/map/overview")
def overview_map():
    if request.args.get("provider") == "kakao":
        key = kakao_maps_key()
        if not key:
            abort(404)
        return kakao_map_response(render_kakao_map(), key)
    return overview_map_markup(), 200, {
        "X-Frame-Options": "SAMEORIGIN",
        "Content-Security-Policy": "frame-ancestors 'self'",
    }


@app.get("/api/data/status")
def api_data_status():
    try:
        status = data_status()
    except (OSError, json.JSONDecodeError, KeyError, TypeError, ValueError):
        return json_error("교통 데이터 상태를 확인하지 못했습니다.", 500)
    return jsonify({"ok": True, "data": status})


@app.get("/api/health")
def api_health():
    try:
        payload, status_code = health_status(data_status())
    except (OSError, json.JSONDecodeError, KeyError, TypeError, ValueError):
        payload = {
            "schemaVersion": 1,
            "ok": False,
            "status": "unavailable",
            "generatedAt": datetime.now(timezone.utc).isoformat(timespec="seconds"),
            "checks": {},
        }
        status_code = 503
    return jsonify(payload), status_code


@app.get("/api/data/service-windows")
def api_service_windows():
    try:
        data = load_service_windows()
    except FileNotFoundError:
        return json_error("공식 운행시간 참고자료를 찾지 못했습니다.", 404)
    except (OSError, json.JSONDecodeError, KeyError, TypeError, ValueError):
        return json_error("공식 운행시간 참고자료 검증에 실패했습니다.", 500)
    return jsonify({"ok": True, "data": data})


def resolve_arrival_target(node_id: str, route_name: str) -> dict | None:
    for node in load_nodes():
        if node["id"] != node_id:
            continue
        for service in node.get("services", []):
            if service.get("routeName") == route_name:
                return {
                    "stopId": node["officialStopId"],
                    "stopName": node["name"],
                    "routeId": service["officialRouteId"],
                    "routeName": service["routeName"],
                    "sequence": service["sequence"],
                }
        return None
    return None


def clear_arrival_cache() -> None:
    """Clear the process-local arrival cache (primarily for tests/restarts)."""
    with _arrival_cache_lock:
        _arrival_cache.clear()


def cached_arrivals(stop_id: str, route_id: str, sequence: int) -> dict:
    """Return arrivals while limiting repeated provider calls for one target."""
    key = (stop_id, route_id, sequence)
    now = time.monotonic()
    with _arrival_cache_lock:
        cached = _arrival_cache.get(key)
        if cached is not None:
            cached_at, payload = cached
            age = max(0.0, now - cached_at)
            if age < ARRIVAL_CACHE_TTL_SECONDS:
                result = copy.deepcopy(payload)
                result["cacheHit"] = True
                result["cacheAgeSeconds"] = round(age, 1)
                result["cacheTtlSeconds"] = ARRIVAL_CACHE_TTL_SECONDS
                return result
            _arrival_cache.pop(key, None)

    payload = fetch_arrivals(stop_id, route_id, sequence)
    stored_at = time.monotonic()
    with _arrival_cache_lock:
        expired = [
            cache_key for cache_key, (cached_at, _) in _arrival_cache.items()
            if stored_at - cached_at >= ARRIVAL_CACHE_TTL_SECONDS
        ]
        for cache_key in expired:
            _arrival_cache.pop(cache_key, None)
        if len(_arrival_cache) >= ARRIVAL_CACHE_MAX_ENTRIES:
            oldest = min(_arrival_cache, key=lambda cache_key: _arrival_cache[cache_key][0])
            _arrival_cache.pop(oldest, None)
        _arrival_cache[key] = (stored_at, copy.deepcopy(payload))

    result = copy.deepcopy(payload)
    result["cacheHit"] = False
    result["cacheAgeSeconds"] = 0.0
    result["cacheTtlSeconds"] = ARRIVAL_CACHE_TTL_SECONDS
    return result


@app.get("/api/data/arrivals")
def api_bus_arrivals():
    node_id = request.args.get("node", "").strip()
    route_name = request.args.get("route", "").strip()
    if not node_id or not route_name:
        return json_error("정류소 node와 노선 route가 필요합니다.", 400)
    try:
        target = resolve_arrival_target(node_id, route_name)
    except (OSError, json.JSONDecodeError, KeyError, TypeError, ValueError):
        return json_error("공식 정류소 자료를 확인하지 못했습니다.", 500)
    if target is None:
        return json_error("선택한 정류소에서 해당 노선을 확인할 수 없습니다.", 400)
    status = arrival_api_status()
    if status["state"] != "ready":
        if status["state"] == "key-missing":
            message = "SEOUL_BUS_API_KEY가 설정되지 않았습니다."
        else:
            message = (
                "공식 예시 주소가 HTTP입니다. 키 전송 위험을 확인한 뒤 "
                "NIGHTWAY_ALLOW_INSECURE_BUS_API=1을 설정하세요."
            )
        return json_error(message, 503)
    try:
        data = cached_arrivals(target["stopId"], target["routeId"], target["sequence"])
    except ArrivalApiError as error:
        return json_error(
            redact_credentials(error, os.environ.get("SEOUL_BUS_API_KEY")), 502
        )
    data["requestedNodeId"] = node_id
    data["requestedStopName"] = target["stopName"]
    data["requestedRouteName"] = target["routeName"]
    return jsonify({"ok": True, "data": data})


@app.post("/api/route")
def api_route():
    payload, error_response = json_object_payload()
    if error_response:
        return error_response

    start, error = parse_text_field(payload, "start", "출발지")
    if error:
        return json_error(error, 400)
    home = None
    if "home" in payload:
        if "end" in payload:
            return json_error("도착 정류소와 집 좌표 중 하나를 지정하세요.", 400)
        point = payload["home"]
        if not isinstance(point, dict):
            return json_error("집의 위도와 경도를 입력하세요.", 400)
        lat, lng = point.get("lat"), point.get("lng")
        if (type(lat) not in (int, float) or not -90 <= lat <= 90
                or type(lng) not in (int, float) or not -180 <= lng <= 180):
            return json_error("집의 위도는 -90~90, 경도는 -180~180 범위의 숫자여야 합니다.", 400)
        home = (float(lat), float(lng))
        end = HOME_NODE_ID
    else:
        end, error = parse_text_field(payload, "end", "도착지")
        if error:
            return json_error(error, 400)
    budget, error = parse_nonnegative_int(payload, "budget", "예산", 40000)
    if error:
        return json_error(error, 400)
    max_walk, error = parse_nonnegative_int(payload, "maxWalk", "최대 도보 시간", 30)
    if error:
        return json_error(error, 400)

    if "departureTime" in payload:
        return json_error("가상 운행표 기능은 제거되었습니다. 현재 공식 정적 데이터로 탐색합니다.", 400)
    multimodal = payload.get("multimodal", start.startswith(GOYANG_PLACE_PREFIX) or end.startswith(GOYANG_PLACE_PREFIX))
    allow_bike = payload.get("allowBike", True)
    if type(multimodal) is not bool or type(allow_bike) is not bool:
        return json_error("교통수단 비교 설정은 참 또는 거짓이어야 합니다.", 400)

    try:
        nodes = {node["id"]: node for node in load_search_nodes()}
    except (OSError, json.JSONDecodeError, KeyError, TypeError, ValueError):
        return json_error("노드 데이터를 불러오지 못했습니다.", 500)
    if start not in nodes or (home is None and end not in nodes):
        return json_error("출발지 또는 도착지 노드를 찾을 수 없습니다.", 400)

    route_id = uuid.uuid4().hex
    route_dir = ROUTES_DIR / route_id
    pending_dir = ROUTES_DIR / f".pending-{route_id}"
    results_path = pending_dir / "results.json"
    try:
        pending_dir.mkdir(parents=True, exist_ok=False)
    except OSError:
        return json_error("경로 결과 저장 공간을 만들지 못했습니다.", 500)

    published = False
    try:
        try:
            arguments = [
                start,
                end,
                budget,
                max_walk,
                result_output_argument(results_path),
            ]
            if home is not None:
                arguments.append(home)
            if multimodal:
                road_cache = trip_road_cache(pending_dir, start, end, nodes, max_walk, allow_bike)
                try:
                    result = run_nightway(*arguments, multimodal=True, road_cache=road_cache, allow_bike=allow_bike)
                finally:
                    (pending_dir / TRIP_CACHE_FILENAME).unlink(missing_ok=True)
            else:
                result = run_nightway(*arguments)
        except subprocess.TimeoutExpired:
            return json_error("경로 탐색 시간이 초과되었습니다.", 504)
        except OSError:
            return json_error("NightWay 실행 파일을 시작하지 못했습니다.", 500)
        except (ValueError, KeyError, TypeError):
            return json_error("교통수단 도로 자료 형식을 확인하세요.", 500)

        if result.returncode != 0:
            detail = (result.stdout + result.stderr).strip()
            message = "경로 탐색 프로그램 실행에 실패했습니다."
            if detail:
                message += f"\n{detail[-2000:]}"
            return json_error(message, 500)

        if not results_path.exists():
            return json_error("경로 결과 파일이 생성되지 않았습니다.", 500)

        try:
            data = json.loads(results_path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            return json_error("경로 결과 파일을 읽지 못했습니다.", 500)
        if not isinstance(data, dict) or not isinstance(data.get("paths"), list):
            return json_error("경로 결과 파일 형식이 올바르지 않습니다.", 500)
        comparison = data.get("mobilityComparison")
        if multimodal and (not isinstance(comparison, dict)
                           or comparison.get("taxiBasis") not in ("none", "estimate", "road")):
            return json_error("교통수단 비교 결과를 확인하지 못했습니다. 탐색 엔진을 다시 빌드하세요.", 500)
        if multimodal and not allow_bike and comparison.get("allowBike") is not False:
            return json_error("따릉이 제외 설정을 확인하지 못했습니다. 탐색 엔진을 다시 빌드하세요.", 500)

        query = data.get("query", {})
        if not isinstance(query, dict):
            return json_error("C++ 결과에 query 정보가 없습니다.", 500)

        expected_query = {
            "start": start,
            "end": end,
            "budget": budget,
            "maxWalkTime": max_walk,
        }
        if home is not None:
            expected_query.update(endLat=home[0], endLng=home[1])
        if any(query.get(key) != value for key, value in expected_query.items()):
            return json_error(
                "요청 조건과 C++ 결과가 일치하지 않습니다. 실행 파일을 다시 빌드하세요.",
                500,
            )

        if query.get("departureTime") is not None or data.get("schemaVersion") == 3:
            return json_error("C++ 실행 파일이 제거된 가상 운행표 형식의 결과를 반환했습니다. 다시 빌드하세요.", 500)
        try:
            validate_results(data)
        except ValueError as error:
            return json_error("경로 결과 검증에 실패했습니다: " + str(error), 500)
        try:
            snapshot_compatibility = route_snapshot_compatibility(data)
        except (OSError, UnicodeDecodeError, json.JSONDecodeError, KeyError, TypeError, ValueError):
            return json_error("공식 버스 스냅샷과 경로 결과를 대조하지 못했습니다.", 500)
        if snapshot_compatibility["state"] != "current":
            return json_error("탐색 실행 파일이 현재 공식 버스 스냅샷 식별정보를 기록하지 않았습니다. 다시 빌드하세요.", 500)
        data["request"] = {
            "start": start,
            "end": end,
            "budget": budget,
            "maxWalk": max_walk,
        }
        data["routeId"] = route_id
        data["snapshotCompatibility"] = snapshot_compatibility
        attach_service_advisories(data)
        try:
            pending_dir.replace(route_dir)
        except OSError:
            return json_error("검증한 경로 결과를 최종 저장하지 못했습니다.", 500)
        published = True
        return jsonify({
            "ok": True,
            "routeId": route_id,
            "console": result.stdout,
            "data": data,
        })
    finally:
        if not published:
            cleanup_pending_route(pending_dir)


@app.get("/api/routes/<route_id>")
def api_saved_route(route_id: str):
    route_dir = route_directory(route_id)
    if route_dir is None:
        return json_error("올바른 routeId가 필요합니다.", 400)

    results_path = route_dir / "results.json"
    if not results_path.is_file():
        archived_dir = archived_route_directory(route_id)
        if archived_dir is not None and (archived_dir / "results.json").is_file():
            return json_error("해당 경로 결과는 보관소로 이동되어 링크로 다시 열 수 없습니다.", 410)
        return json_error("해당 경로 결과를 찾을 수 없습니다.", 404)

    try:
        data = json.loads(results_path.read_text(encoding="utf-8"))
        validate_results(data)
    except (OSError, json.JSONDecodeError, KeyError, TypeError, ValueError):
        return json_error("저장된 경로 결과를 불러오지 못했습니다.", 500)
    if not isinstance(data, dict) or not isinstance(data.get("paths"), list):
        return json_error("저장된 경로 결과 형식이 올바르지 않습니다.", 500)

    try:
        snapshot_compatibility = route_snapshot_compatibility(data)
    except (OSError, UnicodeDecodeError, json.JSONDecodeError, KeyError, TypeError, ValueError):
        return json_error("현재 공식 버스 스냅샷을 확인하지 못했습니다.", 500)
    if snapshot_compatibility["state"] == "stale":
        return json_error("저장된 경로는 현재 공식 버스 스냅샷과 달라 다시 탐색해야 합니다.", 409)
    data["routeId"] = route_id
    data["snapshotCompatibility"] = snapshot_compatibility
    attach_service_advisories(data)
    return jsonify({"ok": True, "routeId": route_id, "data": data})


@app.post("/api/visualize")
def api_visualize():
    payload, error_response = json_object_payload()
    if error_response:
        return error_response

    route_id = payload.get("routeId")
    map_style = payload.get("mapStyle", "schematic")
    if not isinstance(map_style, str) or map_style not in MAP_FILENAMES:
        return json_error("지원하는 지도 형식을 선택하세요.", 400)
    if map_style == "kakao" and not kakao_maps_key():
        return json_error("카카오맵 JavaScript 키를 설정하세요.", 503)
    route_dir = route_directory(route_id)
    if route_dir is None:
        return json_error("올바른 routeId가 필요합니다.", 400)

    results_path = route_dir / "results.json"
    if not results_path.is_file():
        return json_error("해당 경로 결과를 찾을 수 없습니다.", 404)

    try:
        data = json.loads(results_path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return json_error("경로 결과 파일을 읽지 못했습니다.", 500)
    if not isinstance(data, dict) or not isinstance(data.get("paths"), list):
        return json_error("경로 결과 파일 형식이 올바르지 않습니다.", 500)
    if not data["paths"]:
        return json_error("시각화할 경로가 없습니다.", 409)
    try:
        validate_results(data)
    except ValueError as error:
        return json_error("경로 결과 검증에 실패했습니다: " + str(error), 500)

    map_path = route_dir / MAP_FILENAMES[map_style]
    chart_path = route_dir / "pareto.png"
    try:
        if map_style in ("online", "kakao"):
            candidates = data.get("paretoPaths") or data["paths"]
            selected = payload.get("candidate", 0)
            if type(selected) is not int or not 0 <= selected < len(candidates):
                selected = 0
            query = data["query"]
            stored = trip_road_data(query["start"], query["end"])["edges"]
            add_display_geometry(data, selected=selected, stored_edges=stored, seconds=7 if live_road_lookup_enabled() else 0)
            result = run_visualize(results_path, map_path, chart_path, map_style, display_data=data)
        else:
            result = run_visualize(results_path, map_path, chart_path, map_style)
    except subprocess.TimeoutExpired:
        return json_error("지도 생성 시간이 초과되었습니다.", 504)
    except OSError:
        return json_error("시각화 프로그램을 시작하지 못했습니다.", 500)

    if result.returncode != 0:
        detail = (result.stdout + result.stderr).strip()
        message = "시각화 생성에 실패했습니다."
        if detail:
            message += f"\n{detail[-2000:]}"
        return json_error(message, 500)
    if not map_path.is_file() or not chart_path.is_file():
        return json_error("시각화 결과 파일이 생성되지 않았습니다.", 500)

    base_url = f"/output/routes/{route_id}"
    return jsonify({
        "ok": True,
        "routeId": route_id,
        "mapStyle": map_style,
        "console": result.stdout,
        "mapUrl": f"{base_url}/{map_path.name}",
        "chartUrl": f"{base_url}/pareto.png",
    })


@app.get("/output/<path:filename>")
def output_file(filename: str):
    parts = filename.split("/")
    is_route_map = (len(parts) == 3 and parts[0] == "routes" and parts[2] in MAP_FILENAMES.values()
                    and ROUTE_ID_PATTERN.fullmatch(parts[1]))
    if parts[-1] == MAP_FILENAMES["kakao"]:
        key = kakao_maps_key()
        if not (is_route_map and key):
            abort(404)
        route_dir = route_directory(parts[1])
        if route_dir is None:
            abort(404)
        try:
            markup = (route_dir / parts[2]).read_text(encoding="utf-8")
        except (OSError, UnicodeError):
            abort(404)
        return kakao_map_response(markup, key)

    response = send_from_directory(OUTPUT_DIR, filename)
    if is_route_map:
        response.headers["X-Frame-Options"] = "SAMEORIGIN"
        response.headers["Content-Security-Policy"] = "frame-ancestors 'self'"
    return response


STOP_DIRECTORY_HTML = """<!doctype html>
<html lang="ko">
<head>
  <meta charset="utf-8">
  <meta name="viewport" content="width=device-width,initial-scale=1">
  <title>NightWay 지원 장소</title>
  <style>
    * { box-sizing: border-box; }
    body { margin: 0; background: #f1f5f9; color: #13212b; font: 15px/1.5 system-ui, "Malgun Gothic", sans-serif; }
    main { width: min(100% - 28px, 840px); margin: 22px auto; }
    a { color: #205ab3; }
    h1 { font-size: 24px; margin: 10px 0 4px; }
    p { margin: 0 0 10px; }
    form { display: flex; gap: 7px; align-items: end; margin: 16px 0; }
    label { flex: 1; min-width: 0; font-weight: 700; }
    input, button { min-height: 40px; border-radius: 7px; padding: 7px 10px; font: inherit; }
    input { display: block; width: 100%; margin-top: 4px; border: 1px solid #a8b9cb; }
    button { color: white; background: #205ab3; border: 0; cursor: pointer; }
    table { width: 100%; border-collapse: collapse; background: #fff; overflow-wrap: anywhere; }
    th, td { padding: 8px 10px; text-align: left; border: 1px solid #d9e0e7; }
    thead { background: #e5eef9; }
    td:nth-child(2) { font-variant-numeric: tabular-nums; }
    @media (max-width: 540px) { th, td { padding: 6px; font-size: 13px; } }
  </style>
</head>
<body>
  <main>
    <a href="/">NightWay 길찾기</a>
    <h1>지원 장소</h1>
    <p>서울 심야버스 정류소 {{ '{:,}'.format(stops_count) }}곳과 고양시 일산 장소 {{ place_count }}곳을 선택할 수 있습니다.</p>
    <p>일산 장소에서는 택시와 가까운 지점 사이 도보를 비교할 수 있습니다. <a href="/stops?q=일산">일산 목록 보기</a></p>
    <p>서울 심야버스 노선 {{ lines | join(' · ') }}</p>
    <form action="/stops" role="search">
      <label for="stop-search">정류소·장소 이름, 번호 또는 노선
        <input id="stop-search" name="q" value="{{ keyword }}" placeholder="예: 일산동구청, 홍대입구, N26">
      </label>
      <button type="submit">검색</button>
    </form>
    {% if keyword %}<p>검색 결과 {{ '{:,}'.format(stops | length) }}곳 · <a href="/stops">전체 보기</a></p>{% endif %}
    {% if stops %}
    <table aria-label="지원 장소 목록">
      <thead><tr><th scope="col">정류소·장소</th><th scope="col">정류소 번호·지역</th><th scope="col">지원 경로</th></tr></thead>
      <tbody>{% for stop in stops %}<tr><th scope="row">{{ stop.name }}</th><td>{{ stop.area if stop.type == '장소' else stop.officialStopId | default(stop.id) }}</td><td>{{ '택시·근거리 도보' if stop.type == '장소' else stop.routes | default([]) | join(' · ') }}</td></tr>{% endfor %}</tbody>
    </table>
    {% else %}<p>이 검색어와 일치하는 지원 장소가 없습니다.</p>{% endif %}
  </main>
</body>
</html>"""


INDEX_HTML = """
<!doctype html>
<html lang="ko">
<head>
  <meta charset="utf-8">
  <meta name="viewport" content="width=device-width, initial-scale=1">
  <title>NightWay</title>
  <style>
    :root {
      color-scheme: light;
      --ink: #13212b;
      --muted: #66717c;
      --line: #d9e0e7;
      --surface: #f1f5f9;
      --panel: #ffffff;
      --green: #1e7f55;
      --blue: #2266b3;
      --orange: #c65326;
      --purple: #7d4bb8;
      --navy: #17324d;
      --cyan: #0f8797;
    }
    * { box-sizing: border-box; }
    [hidden] { display: none !important; }
    body {
      margin: 0;
      font-family: "Segoe UI", "Malgun Gothic", system-ui, sans-serif;
      color: var(--ink);
      background: var(--surface);
    }
    header {
      height: 60px;
      position: sticky;
      top: 0;
      z-index: 10;
      display: flex;
      align-items: center;
      justify-content: space-between;
      padding: 0 24px;
      border-bottom: 1px solid var(--line);
      background: var(--navy);
      color: #fff;
    }
    h1 { font-size: 21px; margin: 0; letter-spacing: 0; }
    h1 span { color: #8fe0e4; font-size: 12px; font-weight: 600; }
    .header-actions { display: flex; align-items: center; gap: 10px; }
    .status-pill {
      padding: 6px 10px;
      border: 1px solid rgba(255,255,255,.28);
      border-radius: 999px;
      color: #dceaf5;
      font-size: 12px;
      font-weight: 700;
    }
    main {
      display: grid;
      grid-template-columns: clamp(330px, 35vw, 460px) minmax(0, 1fr);
      align-items: start;
      min-height: calc(100dvh - 60px);
    }
    .route-rail { min-width: 0; border-right: 1px solid var(--line); background: var(--panel); }
    #routeForm, #content { min-width: 0; padding: 16px 18px; }
    #routeForm { scroll-margin-top: 60px; }
    #content { border-top: 1px solid var(--line); background: #f6f9fc; scroll-margin-top: 68px; }
    #content.empty { border-inline: 0; border-bottom: 0; border-radius: 0; }
    .form-heading { margin: 0 0 12px; font-size: 21px; }
    .coverage-note { margin: 0 0 10px; color: #4c6279; font-size: 12px; line-height: 1.5; }
    .coverage-note a, .lookup-note a, .query a { color: #1f5f8f; font-weight: 700; }
    .coverage-note a { display: inline-block; margin-left: 6px; }
    label {
      display: block;
      margin: 16px 0 7px;
      font-size: 13px;
      font-weight: 700;
      color: #2c3740;
    }
    input, select, button {
      width: 100%;
      min-height: 40px;
      border-radius: 6px;
      border: 1px solid var(--line);
      font: inherit;
    }
    input, select { padding: 8px 10px; background: #fff; color: var(--ink); }
    button {
      margin-top: 14px;
      border: 0;
      background: #1f5f8f;
      color: white;
      font-weight: 700;
      cursor: pointer;
    }
    button.secondary { background: #38515f; }
    button.ghost { border: 1px solid var(--line); background: #fff; color: var(--navy); }
    button:disabled { opacity: .55; cursor: default; }
    :is(button, input, select, summary, a):focus-visible { outline: 2px solid #197693; outline-offset: 3px; }
    .places { position: relative; display: grid; gap: 8px; padding-right: 49px; }
    .places::before { content: ""; position: absolute; left: 7px; top: 25px; height: 56px; border-left: 2px dotted #a8b9cb; }
    .place { position: relative; display: grid; grid-template-columns: 16px 1fr; align-items: start; gap: 9px; min-width: 0; }
    .place-pin { width: 12px; height: 12px; margin: 19px 0 0 2px; border-radius: 50%; border: 3px solid #2665c2; background: #fff; z-index: 1; }
    .place-pin.end { border-color: #c04456; }
    .place-fields { position: relative; min-width: 0; }
    .place-fields > label { position: absolute; top: 5px; left: 11px; margin: 0; font-size: 11px; color: #53677d; }
    .place-fields > input { min-height: 50px; padding: 19px 10px 4px; font-weight: 650; border-radius: 9px; background: #f6f9fd; }
    .place-fields > input::placeholder { color: #62758c; font-weight: 400; }
    #swapBtn { position: absolute; right: 0; top: 29px; width: 39px; min-height: 39px; border-radius: 10px; margin: 0; font-size: 20px; }
    .destination-choice { display: flex; align-items: center; justify-content: space-between; gap: 8px; margin-top: 8px; }
    .destination-choice label { margin: 0; font-size: 11px; color: var(--muted); }
    .destination-choice select { width: auto; min-height: 30px; padding: 3px 7px; font-size: 12px; }
    .route-limits { display: grid; grid-template-columns: minmax(0, 1.7fr) minmax(85px, 1fr); gap: 10px; }
    .route-limits input { min-width: 0; }
    .with-unit { position: relative; }
    .with-unit input { padding-right: 31px; font-variant-numeric: tabular-nums; }
    .with-unit span { position: absolute; right: 10px; top: 10px; color: #546679; font-size: 13px; pointer-events: none; }
    #maxWalk { appearance: textfield; }
    #maxWalk::-webkit-inner-spin-button { appearance: none; }
    .budget-presets { display: flex; flex-wrap: wrap; gap: 5px; margin-top: 8px; }
    .budget-presets button { width: auto; min-height: 30px; margin: 0; padding: 4px 8px; font-size: 11px; border-radius: 999px; }
    .budget-presets button[aria-pressed="true"] { color: #164fa3; border-color: #8fb6f0; background: #eaf3ff; }
    #formError { margin: 6px 0 0; color: #aa223b; font-size: 12px; }
    #formError:empty { display: none; }
    #routeBtn { min-height: 44px; margin-top: 10px; background: #205ab3; border-radius: 9px; }
    .demo-panel { min-width: 0; padding-top: 11px; margin-top: 13px; border-top: 1px solid var(--line); }
    .demo-panel h2 { font-size: 13px; margin: 0 0 7px; }
    .demo-actions { display: flex; flex-wrap: wrap; gap: 8px; }
    .demo-actions button { width: auto; min-height: 32px; margin: 0; padding: 5px 9px; font-size: 11px; }
    .demo-actions [aria-pressed="true"] { border-color: #197693; background: #e1f1f4; color: #123c52; }
    .demo-budget { margin-top: 10px; }
    .demo-budget p { margin: 0 0 5px; color: var(--muted); font-size: 12px; }
    .data-status {
      margin-top: 14px;
      padding: 12px;
      border: 1px solid #bed8df;
      border-radius: 8px;
      background: #f3fafb;
    }
    .route-utilities { padding: 0 18px 14px; }
    .route-utilities .data-status { margin-top: 8px; padding: 9px 12px; }
    .data-status summary { cursor: pointer; font-size: 14px; font-weight: 700; }
    .data-status[open] summary { margin-bottom: 9px; }
    .data-status-grid { display: grid; grid-template-columns: 1fr 1fr; gap: 6px; }
    .data-status-item { padding: 8px; border-radius: 6px; background: #fff; }
    .data-status-wide { grid-column: 1 / -1; }
    .data-status-item b { display: block; color: var(--muted); font-size: 10px; }
    .data-status-item span { display: block; margin-top: 3px; font-size: 12px; font-weight: 800; }
    .data-status p { margin: 8px 0 0; color: var(--muted); font-size: 11px; line-height: 1.45; }
    .data-status button { min-height: 34px; margin-top: 9px; font-size: 11px; }
    .picked { margin: 3px 0 0 1px; font-size: 11px; color: var(--muted); }
    .picked:empty, .results:empty { display: none; }
    .results {
      position: absolute;
      z-index: 4;
      inset: 100% 0 auto;
      max-height: min(250px, 45vh);
      overflow: auto;
      margin-top: 6px;
      border: 1px solid var(--line);
      border-radius: 9px;
      background: #fff;
      box-shadow: 0 8px 24px #233a5926;
    }
    .node {
      width: 100%;
      margin-top: 0;
      border-radius: 0;
      background: #fff;
      color: var(--ink);
      text-align: left;
      padding: 9px 10px;
      border-bottom: 1px solid #edf1f4;
      cursor: pointer;
    }
    .node:last-child { border-bottom: 0; }
    .node:hover { background: #eef5fa; }
    .node:focus-visible { outline: 2px solid var(--blue); outline-offset: -2px; }
    .lookup-note { padding: 9px 10px; font-size: 13px; color: var(--muted); }
    .node strong { display: block; font-size: 13px; }
    .node span { display: block; margin-top: 2px; font-size: 12px; color: var(--muted); }
    .node .node-direction { overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
    .summary {
      display: grid;
      grid-template-columns: repeat(auto-fit, minmax(min(100%, 140px), 1fr));
      gap: 10px;
      margin-bottom: 16px;
    }
    .metric {
      background: var(--panel);
      border: 1px solid var(--line);
      border-radius: 6px;
      padding: 12px;
    }
    .metric b { display: block; font-size: 12px; color: var(--muted); }
    .metric span { display: block; margin-top: 5px; font-size: 19px; font-weight: 800; }
    .snapshot-warning {
      margin: 12px 0;
      padding: 11px 13px;
      border: 1px solid #e5bd7a;
      border-left: 4px solid #c9771f;
      border-radius: 7px;
      background: #fff8e9;
      color: #70420f;
      font-size: 12px;
      line-height: 1.5;
    }
    .section-title { margin: 22px 0 10px; font-size: 17px; }
    .result-heading { margin: 0 0 9px; font-size: 17px; }
    .candidate-grid { display: grid; gap: 7px; }
    .candidate-card { min-width: 0; }
    .candidate-card button {
      display: block; margin: 0; padding: 10px 12px; text-align: left; color: var(--ink);
      border: 1px solid var(--line); border-radius: 10px; background: var(--panel); font-weight: 500;
    }
    .candidate-card button:hover { border-color: #8ba8d1; }
    .candidate-card button[aria-pressed="true"] { border-color: #2a68c0; background: #edf5ff; box-shadow: inset 3px 0 #2a68c0; }
    .candidate-row, .candidate-main { display: flex; align-items: baseline; justify-content: space-between; gap: 6px 12px; flex-wrap: wrap; }
    .candidate-row { margin-bottom: 4px; }
    .candidate-name, .candidate-rest { color: #50647a; font-size: 11px; }
    .candidate-rest { font-weight: 700; }
    .budget-decision {
      margin-bottom: 14px;
      padding: 16px 18px;
      border: 1px solid #8fc9b3;
      border-left: 5px solid var(--green);
      border-radius: 10px;
      background: #effaf5;
    }
    .budget-decision.blocked { border-color: #e2b57a; border-left-color: var(--orange); background: #fff8ec; }
    .budget-decision .decision-label { color: #217052; font-size: 11px; font-weight: 800; letter-spacing: .06em; }
    .budget-decision.blocked .decision-label { color: #9a5819; }
    .budget-decision h2 { margin: 5px 0 7px; font-size: 20px; }
    .budget-decision p { margin: 4px 0 0; color: #3d5b50; font-size: 13px; line-height: 1.5; }
    .budget-decision.blocked p { color: #70420f; }
    .candidate-role { color: #205ab3; font-size: 12px; font-weight: 800; }
    .candidate-card.cheap .candidate-role { color: #186247; }
    .candidate-main strong { font-size: 20px; }
    .candidate-main b { font-size: 16px; }
    .candidate-burden { display: block; margin-top: 4px; color: #38556b; font-size: 12px; line-height: 1.45; }
    .mode-bar { display: flex; min-height: 13px; overflow: hidden; border-radius: 999px; background: #e6ebef; }
    .mode-segment { min-width: 3px; }
    .mode-walk { background: #2d9b68; }
    .mode-bus { background: #2f6fb2; }
    .mode-bike { background: #7d4bb8; }
    .mode-taxi { background: #dc713c; }
    .mode-wait { background: #e3aa35; }
    .mode-other { background: #7d8993; }
    .mode-legend { margin-top: 7px; color: var(--muted); font-size: 10px; line-height: 1.45; }
    .visual-grid {
      display: grid;
      grid-template-columns: repeat(auto-fit, minmax(min(100%, 320px), 1fr));
      gap: 12px;
      margin-top: 12px;
    }
    .viz-panel {
      padding: 15px;
      border: 1px solid var(--line);
      border-radius: 10px;
      background: var(--panel);
    }
    .viz-panel h3 { margin: 0 0 4px; font-size: 15px; }
    .viz-panel > p { margin: 0 0 10px; color: var(--muted); font-size: 11px; line-height: 1.45; }
    .scatter { display: block; width: 100%; height: auto; min-height: 270px; }
    .scatter .grid { stroke: #dfe6eb; stroke-width: 1; }
    .scatter .axis { stroke: #768693; stroke-width: 1.25; }
    .scatter text { fill: #566671; font-size: 11px; font-family: "Segoe UI", "Malgun Gothic", sans-serif; }
    .scatter .point { stroke: #fff; stroke-width: 3; }
    .scatter .point.cheap { fill: var(--green); }
    .scatter .point.fast { fill: var(--orange); }
    .scatter .point.balanced { fill: var(--cyan); }
    .algo-row { display: grid; grid-template-columns: 135px 1fr 74px; align-items: center; gap: 8px; margin: 9px 0; }
    .algo-label { overflow: hidden; font-size: 11px; font-weight: 700; text-overflow: ellipsis; white-space: nowrap; }
    .algo-track { height: 10px; overflow: hidden; border-radius: 999px; background: #e8edf0; }
    .algo-fill { height: 100%; border-radius: inherit; background: linear-gradient(90deg, var(--blue), var(--cyan)); }
    .algo-value { color: var(--muted); font-size: 10px; text-align: right; }
    .trust-panel { margin-top: 12px; padding: 15px; border: 1px solid #bed8df; border-radius: 10px; background: #f3fafb; }
    .trust-panel h3 { margin: 0 0 10px; font-size: 15px; }
    .arrival-actions { display: grid; gap: 8px; grid-template-columns: repeat(auto-fit, minmax(210px, 1fr)); }
    .arrival-action { padding: 10px; border: 1px solid #c9dce6; border-radius: 8px; background: #fff; }
    .arrival-action button { width: 100%; min-height: 36px; margin: 0 0 7px; font-size: 12px; }
    .arrival-result { min-height: 20px; color: var(--muted); font-size: 12px; line-height: 1.55; }
    .arrival-result strong { color: var(--navy); }
    .arrival-estimates { margin-top: 7px; padding-top: 7px; border-top: 1px solid #e3ebef; }
    .arrival-estimates > div + div { margin-top: 6px; }
    .arrival-estimates span { color: #71808b; font-size: 10px; }
    .arrival-meta { margin-top: 5px; color: #71808b; font-size: 10px; }
    .trust-grid { display: grid; grid-template-columns: repeat(4, minmax(0, 1fr)); gap: 8px; }
    .trust-item { padding: 10px; border-radius: 8px; background: #fff; }
    .trust-item b { display: block; color: var(--muted); font-size: 10px; }
    .trust-item span { display: block; margin-top: 4px; font-size: 15px; font-weight: 800; }
    .road-coverage { margin-top: 12px; }
    .road-coverage h3 { margin: 0 0 4px; font-size: 15px; }
    .road-coverage > p { margin: 0 0 10px; color: var(--muted); font-size: 11px; line-height: 1.45; }
    .road-mode { white-space: nowrap; font-weight: 800; }
    .road-source { color: var(--muted); font-size: 11px; }
    .query {
      margin-bottom: 12px;
      padding: 10px 12px;
      border: 1px solid var(--line);
      border-radius: 6px;
      background: var(--panel);
      color: var(--muted);
      font-size: 13px;
    }
    .query h2 { margin: 0 0 4px; color: var(--navy); font-size: clamp(18px, 2vw, 25px); overflow-wrap: anywhere; }
    .query a { display: inline-block; margin-left: 10px; color: #1f5f8f; font-weight: 700; }
    .result-toolbar {
      display: flex;
      flex-wrap: wrap;
      align-items: end;
      gap: 8px;
      margin: 0 0 12px;
      padding: 10px 12px;
      border: 1px solid var(--line);
      border-radius: 8px;
      background: var(--panel);
    }
    .result-toolbar button { width: auto; min-height: 36px; margin: 0; padding: 7px 12px; font-size: 12px; }
    .copy-feedback { color: var(--green); font-size: 11px; }
    .map-panel {
      position: sticky; top: 60px; display: flex; flex-direction: column;
      min-width: 0; height: calc(100dvh - 60px); min-height: 340px; background: #e7edf0;
      scroll-margin-top: 60px;
    }
    .map-toolbar {
      display: flex; flex-wrap: wrap; align-items: center; justify-content: space-between; gap: 8px;
      min-height: 49px; padding: 8px 14px; background: #fff; border-bottom: 1px solid var(--line);
    }
    #mapContext { font-size: 13px; font-weight: 750; }
    .map-toolbar select { width: auto; min-height: 31px; padding: 4px 8px; font-size: 12px; }
    #mapHint { margin: 0; padding: 5px 14px; background: #fff; font-size: 11px; color: var(--muted); }
    #mapHint:empty { display: none; }
    #mapSlot { position: relative; display: flex; flex: 1; min-height: 0; flex-direction: column; }
    #mapSlot iframe { display: block; width: 100%; height: 100%; flex: 1; border: 0; background: #e7edf0; }
    .map-message { margin: 10px; padding: 10px; font-size: 12px; }
    .map-message[role="status"] { position: absolute; z-index: 1; bottom: 0; left: 50%; transform: translateX(-50%); width: max-content; max-width: 90%; }
    table {
      width: 100%;
      border-collapse: collapse;
      background: var(--panel);
      border: 1px solid var(--line);
      border-radius: 6px;
      overflow: hidden;
    }
    th, td {
      padding: 10px;
      border-bottom: 1px solid var(--line);
      text-align: left;
      font-size: 13px;
    }
    th { background: #eef2f5; color: #394650; }
    tr:last-child td { border-bottom: 0; }
    .path-detail {
      margin-top: 10px;
      border: 1px solid var(--line);
      border-radius: 6px;
      background: var(--panel);
      overflow: hidden;
    }
    .path-detail h3 { margin: 0; padding: 12px; font-size: 15px; background: #f2f6f8; }
    .journey-modes { padding: 8px 12px; }
    .journey-nav { margin: 14px 0; }
    .route-insights { margin-top: 14px; padding: 13px; border: 1px solid var(--line); border-radius: 9px; background: #fff; }
    .route-insights > summary { cursor: pointer; font-size: 14px; font-weight: 700; }
    .step {
      position: relative;
      display: grid;
      gap: 3px;
      padding: 9px 12px 9px 32px;
      border-top: 1px solid var(--line);
      font-size: 13px;
    }
    .step::before { content: ""; position: absolute; top: 0; bottom: 0; left: 16px; width: 2px; background: #cfdfef; }
    .step::after { content: ""; position: absolute; top: 13px; left: 12px; width: 10px; height: 10px; border-radius: 100%; background: #3872c3; border: 2px solid #fff; box-shadow: 0 0 0 1px #3872c3; }
    .step.walk::after { background: #237d58; box-shadow: 0 0 0 1px #237d58; }
    .step b { color: #2f3b44; }
    .step span { color: var(--muted); }
    .step .map-leg { justify-self: start; padding: 5px 9px; font-size: 12px; }
    body:has(#mapStyle option[value="schematic"]:checked) .map-leg { display: none; }
    .via-stops { margin-top: 5px; color: var(--muted); font-size: 12px; }
    .via-stops summary { cursor: pointer; }
    .via-stops ol { margin: 5px 0 0; padding-inline-start: 23px; }
    .home-walk { padding: 10px 12px; border-top: 1px solid var(--line); font-size: 13px; }
    .home-walk a { color: #1f5f8f; font-weight: 700; }
    .home-walk p { margin: 5px 0 0; color: var(--muted); }
    .empty {
      padding: 18px;
      border: 1px solid var(--line);
      border-radius: 6px;
      background: var(--panel);
      color: var(--muted);
    }
    @media (max-width: 1100px) {
      table { display: block; max-width: 100%; overflow-x: auto; white-space: nowrap; }
    }
    @media (max-width: 760px) {
      body { max-width: 100vw; overflow-x: hidden; }
      main { width: 100%; min-width: 0; grid-template-columns: minmax(0, 1fr); }
      header { padding: 0 16px; gap: 8px; }
      h1 { min-width: 0; font-size: 18px; white-space: nowrap; }
      .status-pill { max-width: 44vw; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
      .route-rail { display: contents; }
      #routeForm { grid-row: 1; background: var(--panel); }
      .map-panel { position: relative; top: auto; grid-row: 3; height: min(66dvh, 600px); min-height: 360px; }
      #content { grid-row: 2; }
      .route-utilities { grid-row: 4; }
      input, select, button, .picked, .data-status { min-width: 0; }
      .picked, .data-status p { overflow-wrap: anywhere; }
      .query, .hint { overflow-wrap: anywhere; }
      .trust-grid { grid-template-columns: repeat(2, 1fr); }
    }
    @media (max-width: 480px) {
      h1 span { display: block; }
    }
    @media print {
      body { background: #fff; }
      header, #routeForm, .route-utilities, .result-toolbar, .map-panel { display: none !important; }
      main { display: block; min-height: 0; }
      #content { width: 100%; padding: 0; background: #fff; }
      .candidate-card, .viz-panel, .trust-panel, .path-detail, table { break-inside: avoid; }
      details:not([open]) > :not(summary) { display: block; }
    }
  </style>
</head>
<body>
  <header>
    <h1>NightWay <span>서울 심야버스 경로 비교</span></h1>
    <div class="header-actions">
      <div id="status" class="status-pill" role="status">대기</div>
    </div>
  </header>
  <main>
    <div class="route-rail">
    <form id="routeForm" novalidate>
      <h2 class="form-heading">심야 길찾기</h2>
      <p class="coverage-note">심야버스·도보·따릉이·택시를 예산 안에서 비교합니다. <a href="/stops" target="_blank" rel="noopener">지원 장소 보기</a></p>
      <div class="places">
        <div class="place">
          <span class="place-pin" aria-hidden="true"></span>
          <div class="place-fields">
            <label for="startSearch">출발지</label>
            <input id="startSearch" value="" placeholder="정류소 또는 장소 이름" aria-describedby="startPicked" aria-controls="startResults" autocomplete="off">
            <div id="startPicked" class="picked"></div>
            <div id="startResults" class="results" aria-live="polite" aria-label="출발지 검색 결과"></div>
          </div>
        </div>
        <div id="destinationStop" class="place">
          <span class="place-pin end" aria-hidden="true"></span>
          <div class="place-fields">
            <label for="endSearch">도착지</label>
            <input id="endSearch" value="" placeholder="예: 일산동구청, 홍대입구" aria-describedby="endPicked" aria-controls="endResults" autocomplete="off">
            <div id="endPicked" class="picked"></div>
            <div id="endResults" class="results" aria-live="polite" aria-label="도착지 검색 결과"></div>
          </div>
        </div>
        <div id="destinationHome" class="place" hidden>
          <span class="place-pin end" aria-hidden="true"></span>
          <div class="place-fields">
            <label for="homeCoordinates">집 좌표 (위도, 경도)</label>
            <input id="homeCoordinates" placeholder="예: 37.5727, 127.0090" aria-describedby="homeHint homeCoordinateError" autocomplete="off" spellcheck="false">
            <p id="homeHint" class="hint">지도 앱에서 좌표를 복사해 붙여 넣으세요. 마지막 도보는 직선 거리로 추정합니다.</p>
            <p id="homeCoordinateError" class="hint" aria-live="polite"></p>
          </div>
        </div>
        <button id="swapBtn" type="button" class="ghost" aria-label="출발지와 도착지 바꾸기" title="출발지와 도착지 바꾸기" disabled>↕</button>
      </div>
      <div class="destination-choice">
        <label for="destinationType">도착지 설정</label>
        <select id="destinationType">
          <option value="stop">정류소·장소까지</option>
          <option value="home">집까지</option>
        </select>
      </div>
      <div class="destination-choice">
        <label for="tripModes">비교 교통수단</label>
        <select id="tripModes">
          <option value="all">버스·도보·따릉이·택시</option>
          <option value="bus-taxi">버스·도보·택시</option>
          <option value="bus">버스·도보</option>
        </select>
      </div>
      <div class="route-limits">
        <div><label for="budget">내 이동 예산</label><div class="with-unit"><input id="budget" inputmode="numeric" placeholder="예: 5,000" autocomplete="off" required aria-describedby="formError"><span aria-hidden="true">원</span></div></div>
        <div><label for="maxWalk">최대 도보</label><div class="with-unit"><input id="maxWalk" type="number" inputmode="numeric" value="30" min="0" step="1"><span aria-hidden="true">분</span></div></div>
      </div>
      <div class="budget-presets" role="group" aria-label="예산 빠른 입력">
        <button id="budgetPreset2500" type="button" class="ghost" aria-pressed="false">2,500원</button>
        <button id="budgetPreset5000" type="button" class="ghost" aria-pressed="false">5,000원</button>
        <button id="budgetPreset10000" type="button" class="ghost" aria-pressed="false">10,000원</button>
      </div>
      <p id="formError" role="alert"></p>
      <button id="routeBtn" type="submit" disabled>예산 내 경로 찾기</button>
      <div class="demo-panel" aria-labelledby="demoHeading">
        <h2 id="demoHeading">시연 경로</h2>
        <div class="demo-actions">
          <button id="demoCompare" type="button" class="ghost" disabled>강남역 → 동대문역</button>
          <button id="demoHome" type="button" class="ghost" disabled>강남역 → 집까지 예시</button>
          <button id="demoModes" type="button" class="ghost" disabled>건대입구 → 홍대입구 · 5만 원</button>
          <button id="demoGoyang" type="button" class="ghost" disabled>홍대입구 → 일산동구청</button>
          <button id="demoGoyangBudget" type="button" class="ghost" disabled>건대입구 → 일산동구청 · 3만 원</button>
        </div>
        <div id="demoBudgetPanel" class="demo-budget" hidden>
          <p>같은 경로에서 예산 비교</p>
          <div class="demo-actions" role="group" aria-label="예산별 시연">
            <button id="demoBudget2499" type="button" class="ghost" aria-pressed="false">2,499원</button>
            <button id="demoBudget2500" type="button" class="ghost" aria-pressed="false">2,500원</button>
            <button id="demoBudget5000" type="button" class="ghost" aria-pressed="false">5,000원</button>
          </div>
        </div>
      </div>
    </form>
    <section id="content" class="empty" tabindex="-1" aria-label="경로 결과">출발지와 도착지를 선택하고 이동 예산을 입력하세요.</section>
    <div class="route-utilities">
      <details class="data-status">
        <summary>최근 탐색 결과</summary>
        <select id="recentRoutes" aria-label="최근 탐색 결과" disabled><option value="">저장된 결과 없음</option></select>
        <button id="loadRecentBtn" type="button" class="ghost" disabled>선택한 결과 다시 열기</button>
      </details>
      <details class="data-status">
        <summary>공식 데이터 상태</summary>
        <div class="data-status-grid">
          <div class="data-status-item data-status-wide"><b>서울 심야버스</b><span id="busCoverage">확인 중</span></div>
          <div class="data-status-item data-status-wide"><b>탐색 엔진</b><span id="backendStatus">확인 중</span></div>
          <div class="data-status-item data-status-wide"><b>정류소 자료 기준일</b><span id="busSourceDate">확인 중</span></div>
          <div class="data-status-item data-status-wide"><b>공식 노선 형상</b><span id="busShapeStatus">확인 중</span></div>
          <div class="data-status-item data-status-wide"><b>공식 운행시간 참고</b><span id="serviceWindowStatus">확인 중</span></div>
          <div class="data-status-item data-status-wide"><b>실시간 도착 조회</b><span id="arrivalApiStatus">확인 중</span></div>
        </div>
        <p id="dataStatusMessage" aria-live="polite">서울시 공식 정적 자료를 확인하고 있습니다.</p>
      </details>
    </div>
    </div>
    <section id="mapPanel" class="map-panel" aria-label="경로 지도">
      <div class="map-toolbar">
        <span id="mapContext">{{ '카카오맵' if kakao_enabled else '서울 도로 지도' }}</span>
        <select id="mapStyle" aria-label="지도 표시 방식">
          {% if kakao_enabled %}<option value="kakao" selected>카카오맵</option>{% endif %}
          <option value="online"{% if not kakao_enabled %} selected{% endif %}>도로 지도·위성사진</option>
          <option value="schematic">오프라인 경로도</option>
        </select>
      </div>
      <p id="mapHint"></p>
      <div id="mapSlot"><iframe id="overviewMap" data-map-style="{{ 'kakao' if kakao_enabled else 'online' }}" src="/map/overview{{ '?provider=kakao' if kakao_enabled else '' }}" title="{{ '카카오맵' if kakao_enabled else '서울 도로 지도' }}"></iframe></div>
    </section>
  </main>

  <script>
    const HOME_NODE_ID = "NIGHTWAY_HOME";
    const GOYANG_PLACE_PREFIX = "GOYANG_PLACE_";
    const DEMO_COMPARE = {
      start: "SEOUL_STOP_121000011", startName: "지하철2호선강남역",
      end: "SEOUL_STOP_100000365", endName: "동대문역.흥인지문",
      budget: 5000, maxWalkTime: 30
    };
    const DEMO_HOME = {...DEMO_COMPARE, end: HOME_NODE_ID, endName: "집", endLat: 37.5727, endLng: 127.009};
    const DEMO_MODES = {
      start: "SEOUL_STOP_104000137", startName: "건대입구역1번출구",
      end: "SEOUL_STOP_113000414", endName: "홍대입구역", budget: 50000, maxWalkTime: 30
    };
    const DEMO_GOYANG = {
      start: "SEOUL_STOP_113000414", startName: "홍대입구역",
      end: "GOYANG_PLACE_ILSANDONG_OFFICE", endName: "일산동구청", budget: 50000, maxWalkTime: 30
    };
    const DEMO_GOYANG_BUDGET = {
      ...DEMO_GOYANG, start: "SEOUL_STOP_104000136", startName: "건대입구역사거리.건대병원", budget: 30000
    };
    const DEMO_BUDGETS = [2499, 2500, 5000];
    const BUDGET_PRESETS = [2500, 5000, 10000];
    const state = {
      start: null,
      end: null,
      routeId: null,
      revision: 0,
      routePending: false,
      mapPending: false,
      queuedMapNote: null,
      mapFocus: null,
      candidateIndex: 0,
      backendReady: false
    };
    const HISTORY_KEY = "nightway.routeHistory.v1";
    const ROUTE_ID_PATTERN = /^[0-9a-f]{32}$/;
    const lookups = {
      start: {timer:null,version:0,controller:null},
      end: {timer:null,version:0,controller:null}
    };

    function updateRouteButton() {
      const busy = !state.backendReady || state.routePending;
      document.getElementById("routeBtn").disabled = busy || !state.start || !state.end;
      document.getElementById("swapBtn").disabled = state.routePending || !state.start || !state.end || Boolean(state.end.home);
      document.getElementById("demoCompare").disabled = busy;
      document.getElementById("demoHome").disabled = busy;
      document.getElementById("demoModes").disabled = busy;
      document.getElementById("demoGoyang").disabled = busy;
      document.getElementById("demoGoyangBudget").disabled = busy;
      const comparing = state.start?.id === DEMO_COMPARE.start && state.end?.id === DEMO_COMPARE.end
        && Number(document.getElementById("maxWalk").value) === DEMO_COMPARE.maxWalkTime
        && document.getElementById("tripModes").value === "bus";
      document.getElementById("demoBudgetPanel").hidden = !comparing;
      const selectedBudget = parseBudget(document.getElementById("budget").value);
      for (const amount of DEMO_BUDGETS) {
        const button = document.getElementById(`demoBudget${amount}`);
        button.disabled = busy;
        button.setAttribute("aria-pressed", String(comparing && selectedBudget === amount));
      }
      for (const amount of BUDGET_PRESETS) {
        document.getElementById(`budgetPreset${amount}`).setAttribute("aria-pressed", String(selectedBudget === amount));
      }
    }

    function updateMapButton() {
      const button = document.getElementById("mapBtn");
      if (button) button.disabled = !state.routeId;
    }

    function restoreOverview() {
      state.queuedMapNote = null;
      const slot = document.getElementById("mapSlot");
      const control = document.getElementById("mapStyle").value;
      if (control === "schematic") {
        document.getElementById("mapContext").textContent = "오프라인 경로도";
        slot.innerHTML = '<p class="empty map-message">경로를 찾으면 오프라인 경로도가 표시됩니다.</p>';
        return;
      }
      const kakao = control === "kakao";
      const title = kakao ? "카카오맵" : "서울 도로 지도";
      const provider = kakao ? "kakao" : "online";
      document.getElementById("mapContext").textContent = title;
      if (slot.firstElementChild?.id !== "overviewMap" || slot.firstElementChild.dataset.mapStyle !== provider) {
        slot.innerHTML = `<iframe id="overviewMap" data-map-style="${provider}" src="/map/overview${kakao ? "?provider=kakao" : ""}" title="${title}"></iframe>`;
      }
    }

    function setStatus(text) {
      document.getElementById("status").textContent = text;
    }

    function renderDataStatus(status, message = "") {
      const bus = status && status.bus || {};
      const backend = status && status.backend || {};
      const serviceWindows = bus.serviceWindows || {};
      document.getElementById("busCoverage").textContent = `${Number(bus.routes || 0)}개 노선 · ${Number(bus.stops || 0).toLocaleString()}개 정류소 순서`;
      state.backendReady = backend.state === "ready";
      document.getElementById("backendStatus").textContent = state.backendReady
        ? `${backend.kind === "wsl" ? "WSL" : "Native"} · 실행 가능`
        : backend.message || "실행 준비 안 됨";
      const sourceAge = bus.sourceAgeDays !== null && bus.sourceAgeDays !== undefined
        && Number.isFinite(Number(bus.sourceAgeDays)) ? Number(bus.sourceAgeDays) : null;
      document.getElementById("busSourceDate").textContent = !bus.sourceDate
        ? "기준일 미기록"
        : sourceAge === null
          ? bus.sourceDate
          : sourceAge < 0 ? `${bus.sourceDate} · 미래 기준일 오류` : `${bus.sourceDate} · ${sourceAge}일 경과`;
      const routeShapes = bus.routeShapes || {};
      document.getElementById("busShapeStatus").textContent = routeShapes.state === "ready"
        ? `${Number(routeShapes.routes || 0)}개 노선 · 지도 표시 전용`
        : routeShapes.state === "invalid"
          ? "캐시 검증 실패 · 공식 도로 형상 미확인"
          : "캐시 없음 · 공식 도로 형상 미확인";
      document.getElementById("serviceWindowStatus").textContent = serviceWindows.state === "ready"
        ? `${serviceWindows.sourceUpdatedAt || "갱신일 미기록"} · ${Number(serviceWindows.routes || 0)}개 노선 · 참고 전용`
        : serviceWindows.state === "invalid" ? "운행시간 자료 검증 실패" : "운행시간 참고자료 없음";
      const liveArrivals = bus.liveArrivals || {};
      document.getElementById("arrivalApiStatus").textContent = liveArrivals.state === "ready"
        ? "사용 가능 · 경로 계산과 분리"
        : liveArrivals.state === "insecure-blocked" ? "HTTP 키 전송 확인 필요" : "API 키 미설정";
      document.getElementById("dataStatusMessage").textContent = message || (!state.backendReady
        ? "탐색 엔진을 실행할 수 없습니다. 빌드 파일과 NIGHTWAY_BACKEND 또는 WSL 설치 상태를 확인하세요."
        : liveArrivals.state === "ready"
          ? "실시간 도착정보는 출발 전 참고 조회로 제공하며 현재 경로 계산에는 반영하지 않습니다."
          : "현재 경로 탐색은 서울시 공식 정류소·노선 순서 정적 자료를 사용합니다. 실시간 도착 조회는 API 키 설정 후 사용할 수 있습니다.");
      updateRouteButton();
    }

    async function loadDataStatus() {
      try {
        const response = await fetch("/api/data/status");
        const payload = await readApiResponse(response);
        renderDataStatus(payload.data);
      } catch (error) {
        state.backendReady = false;
        updateRouteButton();
        document.getElementById("dataStatusMessage").textContent = error.message;
      }
    }

    function clearStaleResult() {
      state.revision += 1;
      state.routeId = null;
      state.mapFocus = null;
      document.getElementById("formError").textContent = "";
      document.getElementById("content").className = "empty";
      document.getElementById("content").textContent = state.start && state.end
        ? "이동 예산을 확인한 뒤 경로를 찾아보세요."
        : document.getElementById("destinationType").value === "home"
          ? "출발 정류소를 선택하고 집 좌표를 입력하세요."
          : "검색 결과에서 출발지와 도착지를 선택하세요.";
      restoreOverview();
      setStatus("조건 변경됨");
      updateRouteButton();
    }

    function readRouteHistory() {
      if (typeof localStorage === "undefined") return [];
      try {
        const stored = JSON.parse(localStorage.getItem(HISTORY_KEY) || "[]");
        return Array.isArray(stored) ? stored.filter(item => item && ROUTE_ID_PATTERN.test(item.routeId)
          && typeof item.startName === "string" && typeof item.endName === "string").slice(0, 5) : [];
      } catch (_) {
        return [];
      }
    }

    function renderRouteHistory() {
      const select = document.getElementById("recentRoutes");
      const button = document.getElementById("loadRecentBtn");
      const history = readRouteHistory();
      select.innerHTML = history.length
        ? history.map(item => `<option value="${escapeHtml(item.routeId)}">${escapeHtml(item.startName)} → ${escapeHtml(item.endName)} · ${escapeHtml(item.savedAtLabel)}</option>`).join("")
        : '<option value="">저장된 결과 없음</option>';
      select.disabled = !history.length;
      button.disabled = !history.length;
    }

    function rememberRoute(data, routeId) {
      if (typeof localStorage === "undefined" || !ROUTE_ID_PATTERN.test(routeId)) return;
      const query = data && data.query;
      if (!query || typeof query !== "object") return;
      const item = {
        routeId,
        startName: String(query.startName || query.start || "출발지"),
        endName: String(query.endName || query.end || "도착지"),
        savedAtLabel: new Date().toLocaleString("ko-KR", {month:"numeric", day:"numeric", hour:"2-digit", minute:"2-digit"})
      };
      try {
        const history = readRouteHistory().filter(saved => saved.routeId !== routeId);
        localStorage.setItem(HISTORY_KEY, JSON.stringify([item, ...history].slice(0, 5)));
        renderRouteHistory();
      } catch (_) {
        // Private browsing or a full storage quota must not block route use.
      }
    }

    function forgetRoute(routeId) {
      if (typeof localStorage === "undefined" || !ROUTE_ID_PATTERN.test(String(routeId || ""))) return;
      try {
        const history = readRouteHistory().filter(saved => saved.routeId !== routeId);
        localStorage.setItem(HISTORY_KEY, JSON.stringify(history));
        renderRouteHistory();
      } catch (_) {
        // Local history cleanup is best-effort and must not hide the server error.
      }
    }

    function applyQueryToForm(data) {
      const query = data && data.query;
      if (!query || typeof query !== "object" || !query.start || !query.end) return;
      state.start = {id:String(query.start), name:String(query.startName || query.start)};
      state.end = {id:String(query.end), name:String(query.endName || query.end)};
      const home = query.end === HOME_NODE_ID;
      document.getElementById("tripModes").value = data.mobilityComparison
        ? (data.mobilityComparison.allowBike === false ? "bus-taxi" : "all") : "bus";
      setDestinationType(home);
      const coordinates = document.getElementById("homeCoordinates");
      coordinates.value = home ? `${query.endLat}, ${query.endLng}` : "";
      document.getElementById("homeCoordinateError").textContent = "";
      if (home) state.end.home = {lat: query.endLat, lng: query.endLng};
      for (const target of ["start", "end"]) {
        cancelLookup(target);
        showSelectedStop(target);
      }
      if (Number.isFinite(Number(query.budget))) document.getElementById("budget").value = Number(query.budget).toLocaleString("ko-KR");
      if (Number.isFinite(Number(query.maxWalkTime))) document.getElementById("maxWalk").value = Number(query.maxWalkTime);
    }

    async function loadSavedRoute(routeId) {
      if (!ROUTE_ID_PATTERN.test(String(routeId || "")) || state.routePending) return;
      const revision = ++state.revision;
      state.routePending = true;
      state.routeId = null;
      state.mapFocus = null;
      updateRouteButton();
      setStatus("저장 결과 불러오는 중");
      document.getElementById("content").className = "empty";
      document.getElementById("content").textContent = "저장된 탐색 결과를 불러오는 중입니다.";
      restoreOverview();
      try {
        const response = await fetch(`/api/routes/${encodeURIComponent(routeId)}`);
        if (response.status === 404 || response.status === 409 || response.status === 410) forgetRoute(routeId);
        const payload = await readApiResponse(response);
        if (revision !== state.revision) return;
        applyQueryToForm(payload.data);
        const hasPaths = renderPaths(payload.data);
        finishRoute(payload, hasPaths);
      } catch (error) {
        if (revision !== state.revision) return;
        document.getElementById("content").className = "empty";
        document.getElementById("content").textContent = error.message;
        setStatus("저장 결과 오류");
      } finally {
        state.routePending = false;
        updateRouteButton();
      }
    }

    function nodeHtml(node) {
      if (node.type === "장소") return `<strong>${escapeHtml(node.name)}</strong><span>${escapeHtml(node.area)} · 장소</span>`;
      const extra = node.available !== undefined ? ` · 저장 자료 ${Number(node.available)}대${node.returnAvailable === false ? " · 반납 불가" : node.returnAvailable === true ? " · 반납 가능" : " · 반납 상태 미확인"}` : "";
      const stopId = node.officialStopId || String(node.id || "").replace(/^SEOUL_STOP_/, "");
      const services = Array.isArray(node.services) ? node.services : [];
      const routeNames = services.length ? [...new Set(services.map(service => service.routeName))] : node.routes;
      const routes = Array.isArray(routeNames) ? routeNames.map(escapeHtml).join(" · ") : "";
      const first = services[0];
      const adjacent = first?.nextStopName ? `다음 ${escapeHtml(first.nextStopName)}`
        : first?.previousStopName ? `이전 ${escapeHtml(first.previousStopName)}` : "";
      const direction = first && adjacent ? `${escapeHtml(first.routeName)} · ${Number(first.sequence)}번째 · ${adjacent}` : "";
      return `<strong>${escapeHtml(node.name)}</strong><span>${routes ? `${routes} · ` : ""}정류소 ${escapeHtml(stopId)}${extra}</span>${direction ? `<span class="node-direction">${direction}</span>` : ""}`;
    }

    async function searchNodes(q, target, version = lookups[target].version) {
      const box = document.getElementById(`${target}Results`);
      const lookup = lookups[target];
      if (version !== lookup.version) return;
      const query = q.trim();
      if (!query) {
        box.innerHTML = "";
        return;
      }
      const controller = new AbortController();
      lookup.controller = controller;
      box.innerHTML = '<div class="lookup-note">검색 중…</div>';
      try {
        const res = await fetch(`/api/nodes?q=${encodeURIComponent(query)}`, {signal:controller.signal});
        const nodes = await res.json();
        if (version !== lookup.version) return;
        if (!res.ok) throw new Error(nodes && typeof nodes.error === "string" && nodes.error.trim()
          ? nodes.error : `검색 실패 (HTTP ${res.status})`);
        if (!Array.isArray(nodes) || nodes.some(node => !node || typeof node.id !== "string" || !node.id.trim() || typeof node.name !== "string" || !node.name.trim() || typeof node.type !== "string"))
          throw new Error("서버의 장소 검색 결과 형식이 올바르지 않습니다.");
        box.innerHTML = nodes.length ? nodes.map(node => `<button type="button" class="node" data-id="${escapeHtml(node.id)}" data-name="${escapeHtml(node.name)}">${nodeHtml(node)}</button>`).join("")
          : '<div class="lookup-note">지원 장소 중 일치하는 곳이 없습니다. <a href="/stops" target="_blank" rel="noopener">전체 목록 보기</a></div>';
        box.querySelectorAll(".node").forEach(el => {
          el.addEventListener("click", () => {
            if (version !== lookup.version) return;
            lookup.version += 1;
            clearTimeout(lookup.timer);
            state[target] = { id: el.dataset.id, name: el.dataset.name };
            showSelectedStop(target);
            clearStaleResult();
            const next = target === "end" || state.end ? "budget"
              : document.getElementById("destinationType").value === "home" ? "homeCoordinates" : "endSearch";
            document.getElementById(next).focus();
          });
        });
      } catch (error) {
        if (version !== lookup.version || error.name === "AbortError") return;
        box.textContent = error.name === "SyntaxError" ? "서버가 올바른 검색 JSON을 보내지 않았습니다." : `장소 검색 오류: ${error.message}`;
      } finally {
        if (lookup.controller === controller) lookup.controller = null;
      }
    }

    function bindSearch(id, target) {
      const input = document.getElementById(id);
      const results = document.getElementById(`${target}Results`);
      input.addEventListener("input", event => {
        const lookup = cancelLookup(target);
        state[target] = null;
        document.getElementById(`${target}Picked`).textContent = "";
        results.innerHTML = "";
        clearStaleResult();
        const query = event.target.value;
        const version = lookup.version;
        lookup.timer = setTimeout(() => searchNodes(query, target, version), 160);
      });
      input.addEventListener("keydown", event => {
        if (event.isComposing || state[target]) return;
        if (event.key === "Escape") {
          cancelLookup(target);
          results.innerHTML = "";
        } else if (["ArrowDown", "Enter"].includes(event.key) && input.value.trim()) {
          event.preventDefault();
          const first = results.querySelectorAll(".node")[0];
          if (first) first.focus();
          else if (!lookups[target].controller) {
            const lookup = cancelLookup(target);
            searchNodes(input.value, target, lookup.version);
          }
        }
      });
      results.addEventListener("keydown", event => {
        if (event.key === "Escape") {
          event.preventDefault();
          results.innerHTML = "";
          input.focus();
        } else if (event.key === "ArrowUp" || event.key === "ArrowDown") {
          event.preventDefault();
          const buttons = Array.from(results.querySelectorAll(".node"));
          const next = buttons.indexOf(event.target) + (event.key === "ArrowDown" ? 1 : -1);
          if (next < 0) input.focus();
          else buttons[next]?.focus();
        }
      });
      input.parentElement?.addEventListener("focusout", event => {
        if (!input.parentElement.contains(event.relatedTarget)) {
          cancelLookup(target);
          results.innerHTML = "";
        }
      });
    }

    function cancelLookup(target) {
      const lookup = lookups[target];
      lookup.version += 1;
      clearTimeout(lookup.timer);
      if (lookup.controller) lookup.controller.abort();
      return lookup;
    }

    function showSelectedStop(target) {
      const stop = state[target];
      const selected = stop && !stop.home;
      document.getElementById(`${target}Search`).value = selected ? stop.name : "";
      document.getElementById(`${target}Picked`).textContent = selected
        ? stop.id.startsWith(GOYANG_PLACE_PREFIX) ? "고양시 일산 · 장소" : `정류소 ${shortStopId(stop.id)}`
        : "";
      document.getElementById(`${target}Results`).innerHTML = "";
    }

    function parseHomeCoordinates(value) {
      const parts = value.trim().split(/\s*,\s*|\s+/);
      if (parts.length !== 2 || parts.some(part => !/^[+-]?\d+(?:\.\d+)?$/.test(part))) return null;
      const [lat, lng] = parts.map(Number);
      return Math.abs(lat) <= 90 && Math.abs(lng) <= 180 ? {lat, lng} : null;
    }

    function setDestinationType(home) {
      document.getElementById("destinationType").value = home ? "home" : "stop";
      document.getElementById("destinationStop").hidden = home;
      document.getElementById("destinationHome").hidden = !home;
      const style = document.getElementById("mapStyle");
      if (home) style.value = "schematic";
      else if (!style.value) style.value = "online";
      document.getElementById("mapHint").textContent = home
        ? "집까지 경로는 오프라인이 기본입니다. 온라인 지도를 고르면 표시 지역의 배경을 외부 서버에서 가져옵니다."
        : "";
    }

    function updateHomeDestination() {
      const value = document.getElementById("homeCoordinates").value;
      const home = parseHomeCoordinates(value);
      state.end = home ? {id: HOME_NODE_ID, name: "집", home} : null;
      document.getElementById("homeCoordinateError").textContent = value.trim() && !home
        ? "위도, 경도 순서로 유효한 숫자 두 개를 입력하세요." : "";
    }

    function escapeHtml(value) {
      return String(value)
        .replaceAll("&", "&amp;")
        .replaceAll("<", "&lt;")
        .replaceAll(">", "&gt;")
        .replaceAll('"', "&quot;")
        .replaceAll("'", "&#039;");
    }

    async function readApiResponse(response) {
      const text = await response.text();
      let payload;
      try {
        payload = JSON.parse(text);
      } catch (_error) {
        throw new Error(`서버가 올바른 JSON 응답을 보내지 않았습니다. (HTTP ${response.status})`);
      }
      if (!response.ok || !payload.ok) {
        throw new Error(payload.error || `요청에 실패했습니다. (HTTP ${response.status})`);
      }
      return payload;
    }

    function finiteNumber(value, fallback = 0) {
      const parsed = Number(value);
      return Number.isFinite(parsed) ? parsed : fallback;
    }

    function parseBudget(value) {
      const input = String(value).trim();
      return /^(?:\d+|\d{1,3}(?:,\d{3})+)$/.test(input) ? Number(input.replaceAll(",", "")) : NaN;
    }

    function pathRole(path, paths) {
      const cost = finiteNumber(path.totalCost);
      const time = finiteNumber(path.totalTime);
      const minCost = Math.min(...paths.map(item => finiteNumber(item.totalCost)));
      const minTime = Math.min(...paths.map(item => finiteNumber(item.totalTime)));
      if (cost === minCost && time === minTime) return {key:"balanced", label:"예산 내 추천"};
      if (time === minTime) return {key:"fast", label:"예산 내 최단시간"};
      if (cost === minCost) return {key:"cheap", label:"최저 비용"};
      return {key:"balanced", label:"균형 선택"};
    }

    function renderBudgetDecision(data, paths) {
      const query = data && data.query || {};
      const budget = Math.max(0, finiteNumber(query.budget));
      if (!paths.length) {
        const analysis = data && data.budgetAnalysis || {};
        const minimum = analysis.minimumRequiredCost;
        if (minimum !== null && minimum !== undefined && Number.isFinite(Number(minimum))) {
          const required = Math.max(0, Number(minimum));
          const shortfall = Math.max(0, finiteNumber(analysis.shortfall, required - budget));
          return `<div class="budget-decision blocked"><div class="decision-label">예산 조건 확인</div><h2>찾은 경로 중 가장 저렴한 경로까지 ${shortfall.toLocaleString()}원 부족합니다</h2><p>최대 도보 ${Number(query.maxWalkTime || 0)}분 조건에서 확인된 최소 비용은 ${required.toLocaleString()}원입니다.</p>${shortfall ? `<button id="applyMinimumBudget" type="button" class="ghost">${required.toLocaleString()}원으로 다시 찾기</button>` : ""}</div>`;
        }
        const next = query.end === HOME_NODE_ID
          ? "집 좌표를 확인하거나 최대 도보 시간을 늘려 다시 탐색하세요."
          : "최대 도보 시간을 늘리거나 다른 공식 정류소를 선택해 다시 탐색하세요.";
        return `<div class="budget-decision blocked"><div class="decision-label">경로 연결 확인</div><h2>현재 조건으로 연결되는 경로가 없습니다</h2><p>예산 ${budget.toLocaleString()}원 · 최대 도보 ${Number(query.maxWalkTime || 0)}분 조건입니다. ${next}</p></div>`;
      }
      const recommended = [...paths].sort((a,b) => finiteNumber(a.totalTime)-finiteNumber(b.totalTime)
        || finiteNumber(a.totalCost)-finiteNumber(b.totalCost))[0];
      const cheapest = [...paths].sort((a,b) => finiteNumber(a.totalCost)-finiteNumber(b.totalCost)
        || finiteNumber(a.totalTime)-finiteNumber(b.totalTime))[0];
      const cost = finiteNumber(recommended.totalCost);
      const time = finiteNumber(recommended.totalTime);
      const remaining = Math.max(0, budget - cost);
      const savings = Math.max(0, cost - finiteNumber(cheapest.totalCost));
      const extraMinutes = Math.max(0, finiteNumber(cheapest.totalTime) - time);
      const alternative = cheapest !== recommended
        ? ` 최저가 대안은 ${finiteNumber(cheapest.totalCost).toLocaleString()}원이며 ${savings.toLocaleString()}원을 아끼는 대신 ${extraMinutes}분 더 걸립니다.` : "";
      return `<div class="budget-decision"><div class="decision-label">예산 내 최단시간 추천</div><h2>${cost.toLocaleString()}원 · ${time}분</h2><p>입력 예산 ${budget.toLocaleString()}원 안에서 가장 빠른 후보이며, 도착 후 남는 예산은 ${remaining.toLocaleString()}원입니다.${alternative}</p></div>`;
    }

    function modeClass(mode) {
      if (mode === "도보") return "mode-walk";
      if (mode === "버스") return "mode-bus";
      if (mode === "따릉이") return "mode-bike";
      if (mode === "택시") return "mode-taxi";
      return "mode-other";
    }

    function renderModeCoverage(data) {
      const comparison = data.mobilityComparison;
      if (!comparison) {
        const model = data.routingModel;
        return model?.taxiEdges === 0 && model?.bikeEdges === 0
          ? '<p class="coverage-note">이 결과는 심야버스·도보 기준입니다. 전체 수단 설정에서 택시와 따릉이도 비교할 수 있습니다.</p>' : "";
      }
      const notes = [];
      if (comparison.taxiBasis === "road") notes.push("도로망이 확인된 택시 구간은 자동차 거리·시간을 사용합니다.");
      if (comparison.taxiBasis === "estimate") notes.push("택시 거리·시간은 지도 좌표로 추정합니다.");
      if (comparison.taxiBasis !== "none") {
        const fromGoyang = data.query?.start?.startsWith(GOYANG_PLACE_PREFIX);
        const tariff = fromGoyang ? "고양 중형택시 23~04시" : "서울 중형택시 23~02시";
        notes.push(`요금은 ${tariff} 거리요금 기준이며 저속·호출·시계외 요금은 별도입니다.`);
      }
      if (comparison.bikeBasis === "road") notes.push("따릉이 주행은 자전거 도로망 기준 예상 시간입니다. 대여소 재고와 반납 가능 여부는 출발 전에 확인하세요.");
      else if (data.bikeModel) notes.push("따릉이는 저장된 대여소 좌표로 주행을 추정합니다. 재고와 반납 가능 여부는 출발 전에 확인하세요.");
      return notes.length ? `<p class="coverage-note">${notes.join(" ")}</p>` : "";
    }

    function renderModeBar(path, timeModel) {
      const segments = [];
      (path.steps || []).forEach(step => {
        const wait = timeModel ? Math.max(0, finiteNumber(step.waitTime)) : 0;
        const travel = timeModel && step.travelTime !== undefined
          ? Math.max(0, finiteNumber(step.travelTime))
          : Math.max(0, finiteNumber(step.time) - wait);
        if (travel > 0) segments.push({label:String(step.mode || "기타"), value:travel, css:modeClass(step.mode)});
        if (wait > 0) segments.push({label:"대기", value:wait, css:"mode-wait"});
      });
      const total = segments.reduce((sum, item) => sum + item.value, 0);
      if (!total) return '<div class="mode-bar" aria-label="시간 구성 없음"></div><div class="mode-legend">시간 구성이 없습니다.</div>';
      const bar = segments.map(item => `<span class="mode-segment ${item.css}" style="width:${Math.max(1, item.value / total * 100).toFixed(2)}%" title="${escapeHtml(item.label)} ${item.value}분"></span>`).join("");
      const grouped = new Map();
      segments.forEach(item => grouped.set(item.label, (grouped.get(item.label) || 0) + item.value));
      const legend = [...grouped.entries()].map(([label, value]) => `${escapeHtml(label)} ${value}분`).join(" · ");
      return `<div class="mode-bar" aria-label="교통수단별 시간 구성">${bar}</div><div class="mode-legend">${legend}</div>`;
    }

    function renderParetoScatter(paths) {
      const points = paths.filter(path => Number.isFinite(Number(path.totalCost)) && Number.isFinite(Number(path.totalTime)));
      if (!points.length) return '<div class="empty">표시할 비용·시간 데이터가 없습니다.</div>';
      const width = 620, height = 300, left = 72, right = 26, top = 30, bottom = 52;
      const costs = points.map(path => finiteNumber(path.totalCost));
      const times = points.map(path => finiteNumber(path.totalTime));
      const minCost = Math.min(...costs), maxCost = Math.max(...costs);
      const minTime = Math.min(...times), maxTime = Math.max(...times);
      const costRange = Math.max(1, maxCost - minCost);
      const timeRange = Math.max(1, maxTime - minTime);
      const x = value => left + (value - minCost) / costRange * (width - left - right);
      const y = value => top + (value - minTime) / timeRange * (height - top - bottom);
      const grid = [0, .25, .5, .75, 1].map(ratio => {
        const gx = left + ratio * (width - left - right);
        const gy = top + ratio * (height - top - bottom);
        return `<line class="grid" x1="${gx}" y1="${top}" x2="${gx}" y2="${height-bottom}"/><line class="grid" x1="${left}" y1="${gy}" x2="${width-right}" y2="${gy}"/>`;
      }).join("");
      const marks = points.map((path, index) => {
        const role = pathRole(path, points);
        const px = x(finiteNumber(path.totalCost));
        const py = y(finiteNumber(path.totalTime));
        const anchor = px > width - 150 ? "end" : "start";
        const tx = px + (anchor === "end" ? -11 : 11);
        return `<circle class="point ${role.key}" cx="${px.toFixed(1)}" cy="${py.toFixed(1)}" r="8"><title>${escapeHtml(path.label)} · ${finiteNumber(path.totalCost).toLocaleString()}원 · ${finiteNumber(path.totalTime)}분</title></circle><text x="${tx.toFixed(1)}" y="${(py-10).toFixed(1)}" text-anchor="${anchor}">${escapeHtml(role.label)}</text>`;
      }).join("");
      return `<svg class="scatter" viewBox="0 0 ${width} ${height}" role="img" aria-label="비용과 시간 Pareto 후보 산점도">
        ${grid}<line class="axis" x1="${left}" y1="${height-bottom}" x2="${width-right}" y2="${height-bottom}"/><line class="axis" x1="${left}" y1="${top}" x2="${left}" y2="${height-bottom}"/>
        <text x="${left}" y="${height-25}">${minCost.toLocaleString()}원</text><text x="${width-right}" y="${height-25}" text-anchor="end">${maxCost.toLocaleString()}원</text>
        <text x="${left-12}" y="${top+4}" text-anchor="end">${minTime}분</text><text x="${left-12}" y="${height-bottom+4}" text-anchor="end">${maxTime}분</text>
        <text x="${(left+width-right)/2}" y="${height-4}" text-anchor="middle">비용</text><text transform="translate(17 ${(top+height-bottom)/2}) rotate(-90)" text-anchor="middle">총 시간</text>${marks}
      </svg>`;
    }

    function renderCandidateCards(paths, budget, selectedIndex) {
      return paths.map((path, index) => {
        const role = pathRole(path, paths);
        const cost = finiteNumber(path.totalCost);
        const time = finiteNumber(path.totalTime);
        const remaining = budget - cost;
        const balance = remaining < 0 ? `예산 ${Math.abs(remaining).toLocaleString()}원 초과` : `남는 예산 ${remaining.toLocaleString()}원`;
        const burden = pathBurden(path);
        const travelModes = [...new Set((path.steps || []).map(step => step.mode).filter(mode => mode !== "도보"))];
        const travelText = travelModes.join(" + ") || "도보";
        const busText = burden.busBoardings
          ? `버스 탑승 ${burden.busBoardings}회 · ${burden.transfers ? `환승 ${burden.transfers}회` : "환승 없음"}`
          : "버스 탑승 없음";
        const selected = index === selectedIndex;
        return `<article id="candidateCard${index}" class="candidate-card ${role.key}" data-selected="${selected}">
          <button id="candidateButton${index}" type="button" aria-pressed="${selected}" aria-controls="mapPanel selectedJourney">
            <span class="candidate-row"><span class="candidate-role">${escapeHtml(role.label)}</span><span class="candidate-name">${escapeHtml(travelText)}</span></span>
            <span class="candidate-main"><strong>${time}분</strong><b>${cost.toLocaleString()}원</b><span class="candidate-rest">${balance}</span></span>
            <span class="candidate-burden">도보 ${burden.walkMinutes}분${burden.busBoardings ? ` · ${busText}` : ""}${burden.bikeRentals ? ` · 따릉이 대여 ${burden.bikeRentals}회` : ""}</span>
          </button>
        </article>`;
      }).join("");
    }

    function pathBurden(path) {
      const steps = Array.isArray(path && path.steps) ? path.steps : [];
      const derivedBoardings = steps.filter(step => step && step.mode === "버스" && step.busBoarding === true).length;
      const derivedWalk = steps
        .filter(step => step && step.mode === "도보")
        .reduce((total, step) => total + Math.max(0, finiteNumber(step.time)), 0);
      const derivedRentals = steps.filter(step => step && step.bikeAction === "대여").length;
      const busBoardings = Number.isFinite(Number(path && path.busBoardings))
        ? Math.max(0, Math.trunc(Number(path.busBoardings))) : derivedBoardings;
      const walkMinutes = Number.isFinite(Number(path && path.totalWalkTime))
        ? Math.max(0, Math.trunc(Number(path.totalWalkTime))) : derivedWalk;
      const bikeRentals = Number.isFinite(Number(path && path.bikeRentals))
        ? Math.max(0, Math.trunc(Number(path.bikeRentals))) : derivedRentals;
      return {busBoardings, transfers:Math.max(0, busBoardings - 1), walkMinutes, bikeRentals};
    }

    function renderAlgorithmBars(paths) {
      const usable = paths.filter(path => Number.isFinite(Number(path.visitedCount)));
      const maxVisited = Math.max(1, ...usable.map(path => finiteNumber(path.visitedCount)));
      return usable.map(path => {
        const visited = finiteNumber(path.visitedCount);
        const width = Math.max(2, visited / maxVisited * 100);
        const elapsed = path.elapsedUs === undefined ? "" : ` · ${finiteNumber(path.elapsedUs).toLocaleString()}µs`;
        return `<div class="algo-row"><div class="algo-label" title="${escapeHtml(path.label)}">${escapeHtml(path.label)}</div><div class="algo-track"><div class="algo-fill" style="width:${width.toFixed(1)}%"></div></div><div class="algo-value">${visited}개${elapsed}</div></div>`;
      }).join("") || '<div class="empty">탐색량 데이터가 없습니다.</div>';
    }

    function renderTrustPanel(data, paths) {
      const model = data.routingModel || {};
      const routedEdges = finiteNumber(model.routedEdges);
      const pruned = finiteNumber(model.prunedFallbackEdges);
      const strict = model.strictRoadCoverage === true;
      const coverageTotal = strict ? routedEdges + pruned : 0;
      const coverageRate = coverageTotal ? routedEdges / coverageTotal * 100 : 0;
      const sourceSteps = paths.flatMap(path => path.steps || []).filter(step => step.routingSource).length;
      return `<div class="trust-panel">
        <h3>데이터 적용 범위와 신뢰도</h3>
        <div class="trust-grid">
          <div class="trust-item"><b>도로 경로 캐시</b><span>${routedEdges ? `${routedEdges}개 간선${coverageTotal ? ` · ${coverageRate.toFixed(1)}%` : ""}` : "추정 모델"}</span></div>
          <div class="trust-item"><b>현재 후보 실제 형상</b><span>${sourceSteps}개 단계</span></div>
          <div class="trust-item"><b>엄격 모드</b><span>${strict ? "적용" : "미적용"}${pruned ? ` · ${pruned.toLocaleString()} 제외` : ""}</span></div>
          <div class="trust-item"><b>데이터 방식</b><span>공식 정적 스냅샷</span></div>
        </div>
        <p class="hint">버스 정류소와 노선 순서는 서울시 공식 자료입니다. 정류소 간 시간은 추정값이며 실시간 도착·교통 상황은 반영하지 않습니다.</p>
      </div>`;
    }

    function officialServiceFor(data, routeId) {
      const advisory = data && data.officialServiceWindows;
      const services = advisory && Array.isArray(advisory.services) ? advisory.services : [];
      return services.find(service => service && service.routeId === routeId) || null;
    }

    function routeLabel(data, routeId) {
      if (!routeId) return "";
      const service = officialServiceFor(data, routeId);
      return service ? service.routeName : routeId;
    }

    function renderOfficialServiceWindows(data) {
      const advisory = data && data.officialServiceWindows;
      if (!advisory || !Array.isArray(advisory.services) || !advisory.services.length) return "";
      const rows = advisory.services.map(service => {
        const headway = service.headwayMinMinutes === service.headwayMaxMinutes
          ? `${Number(service.headwayMinMinutes)}분`
          : `${Number(service.headwayMinMinutes)}~${Number(service.headwayMaxMinutes)}분`;
        return `<tr><td><b>${escapeHtml(service.routeName)}</b></td><td>${service.terminals.map(escapeHtml).join(" ↔ ")}</td><td>${escapeHtml(service.firstDeparture)}~${escapeHtml(service.lastDeparture)}</td><td>${headway}</td></tr>`;
      }).join("");
      return `<div class="trust-panel">
        <h3>이 경로에 포함된 공식 운행시간 참고</h3>
        <table><thead><tr><th>노선</th><th>기종점</th><th>노선 첫차~막차</th><th>배차 범위</th></tr></thead><tbody>${rows}</tbody></table>
        <p class="hint">서울시 공개표 갱신일 ${escapeHtml(advisory.sourceUpdatedAt)}. 노선 전체 범위이며 방향별 정류소 출발시각·실시간 도착정보가 아닙니다. 이 값으로 대기시간을 계산하지 않았습니다. <a href="${escapeHtml(advisory.sourceUrl)}" target="_blank" rel="noopener noreferrer">서울시 원문 확인</a></p>
      </div>`;
    }

    function liveArrivalBoardings(data, paths) {
      const unique = new Map();
      for (const path of paths || []) {
        let minutesToStop = 0;
        for (const step of path.steps || []) {
          if (step.mode !== "버스" || step.busBoarding === false || !step.from || !step.routeId) {
            minutesToStop += Math.max(0, finiteNumber(step.time));
            continue;
          }
          const routeName = routeLabel(data, step.routeId);
          const key = `${step.from}\u001f${routeName}`;
          if (!unique.has(key)) {
            unique.set(key, {
              nodeId: String(step.from),
              stopName: String(step.fromName || step.from),
              routeName: String(routeName),
              scenarios: []
            });
          }
          unique.get(key).scenarios.push({
            label: String(path.label || "추천 경로"),
            totalTime: Math.max(0, finiteNumber(path.totalTime)),
            minutesToStop: Math.max(0, minutesToStop)
          });
          break;
        }
      }
      return [...unique.values()];
    }

    function renderLiveArrivalPanel(data, paths) {
      const boardings = liveArrivalBoardings(data, paths);
      if (!boardings.length) return "";
      const status = data && data.liveArrivalStatus;
      if (status && status.state && status.state !== "ready") {
        const message = status.state === "insecure-blocked"
          ? "공식 예시 주소가 HTTP이므로 서비스 키 전송 안전 확인이 필요합니다. 서버에서 NIGHTWAY_ALLOW_INSECURE_BUS_API=1을 명시적으로 설정해야 합니다."
          : "서버에 SEOUL_BUS_API_KEY가 설정되지 않아 실시간 도착 조회 버튼을 비활성화했습니다.";
        return `<div class="trust-panel">
          <h3>첫 버스 실시간 도착 확인</h3>
          <p class="hint">${message} 정적 경로 결과는 그대로 사용할 수 있습니다.</p>
        </div>`;
      }
      const actions = boardings.map((item, index) => `<div class="arrival-action">
        <button type="button" class="arrival-check" data-node="${escapeHtml(item.nodeId)}" data-route="${escapeHtml(item.routeName)}" data-target="arrivalResult${index}" data-scenarios="${escapeHtml(JSON.stringify(item.scenarios))}">${escapeHtml(item.routeName)} · ${escapeHtml(item.stopName)} 도착 확인</button>
        <div id="arrivalResult${index}" class="arrival-result" aria-live="polite">버튼을 누르면 서울시 실시간 도착정보를 조회합니다.</div>
      </div>`).join("");
      return `<div class="trust-panel">
        <h3>첫 버스 실시간 도착 확인</h3>
        <div class="arrival-actions">${actions}</div>
        <p class="hint">현재 위치에서 첫 탑승 정류장까지 걸리는 시간을 뺀 예상 대기와 대기 포함 참고 총시간을 함께 계산합니다. 제공기관 지연·누락 가능성이 있어 후보 순위와 저장된 경로 총시간은 바꾸지 않습니다.</p>
      </div>`;
    }

    function liveWaitEstimates(data, scenarios) {
      const arrivals = (data && Array.isArray(data.arrivals) ? data.arrivals : [])
        .filter(item => Number.isFinite(Number(item.estimatedSeconds)))
        .slice()
        .sort((left, right) => Number(left.estimatedSeconds) - Number(right.estimatedSeconds));
      const results = [];
      const seen = new Set();
      for (const scenario of scenarios || []) {
        const minutesToStop = Math.max(0, finiteNumber(scenario.minutesToStop));
        const totalTime = Math.max(0, finiteNumber(scenario.totalTime));
        const key = `${totalTime}\u001f${minutesToStop}`;
        if (seen.has(key)) continue;
        seen.add(key);
        const catchable = arrivals.find(item => Number(item.estimatedSeconds) >= minutesToStop * 60);
        if (!catchable) {
          results.push({available:false, label:String(scenario.label || "추천 경로"), minutesToStop, totalTime});
          continue;
        }
        const waitMinutes = Math.max(0, Math.ceil(Number(catchable.estimatedSeconds) / 60 - minutesToStop));
        results.push({
          available: true,
          label: String(scenario.label || "추천 경로"),
          minutesToStop,
          waitMinutes,
          adjustedTotalTime: totalTime + waitMinutes,
          arrivalOrder: Number(catchable.order) || null
        });
      }
      return results;
    }

    function renderArrivalPayload(data, scenarios = []) {
      const arrivals = data && Array.isArray(data.arrivals) ? data.arrivals : [];
      const rows = arrivals.map(item => {
        const minutes = Number.isFinite(Number(item.estimatedSeconds))
          ? ` · 약 ${Math.max(0, Math.ceil(Number(item.estimatedSeconds) / 60))}분`
          : "";
        const remaining = Number.isFinite(Number(item.remainingStops))
          ? ` · ${Number(item.remainingStops)}정류소 전`
          : "";
        const last = item.lastBus === true ? " · 막차 표시" : "";
        const vehicle = item.vehicleNumber ? ` · ${escapeHtml(item.vehicleNumber)}` : "";
        return `<div><strong>${Number(item.order) || "-"}번째 차량</strong> ${escapeHtml(item.message || "도착 정보 제공")}${minutes}${remaining}${vehicle}${last}</div>`;
      }).join("");
      const estimates = liveWaitEstimates(data, scenarios);
      const estimateRows = estimates.length ? `<div class="arrival-estimates">${estimates.map(item => item.available
        ? `<div><strong>대기 약 ${item.waitMinutes}분 · 참고 총시간 ${item.adjustedTotalTime}분</strong><br><span>정류장까지 ${item.minutesToStop}분, ${item.arrivalOrder || "선택"}번째 도착 차량 기준</span></div>`
        : `<div><strong>대기 포함 시간 계산 불가</strong><br><span>현재 표시 차량은 정류장 도착 예상 ${item.minutesToStop}분보다 먼저 지나갑니다.</span></div>`
      ).join("")}</div>` : "";
      const age = Number.isFinite(Number(data && data.cacheAgeSeconds))
        ? Math.max(0, Math.round(Number(data.cacheAgeSeconds)))
        : 0;
      const freshness = data && data.cacheHit
        ? `${age}초 전 조회 결과 재사용`
        : "방금 제공기관에서 조회";
      const ttl = Number.isFinite(Number(data && data.cacheTtlSeconds))
        ? Math.max(1, Math.round(Number(data.cacheTtlSeconds)))
        : 20;
      return `${rows || "현재 제공된 도착 예정 차량이 없습니다."}${estimateRows}<div class="arrival-meta">${freshness} · ${ttl}초 서버 캐시</div>`;
    }

    function bindArrivalActions() {
      const content = document.getElementById("content");
      if (!content || typeof content.querySelectorAll !== "function") return;
      content.querySelectorAll(".arrival-check").forEach(button => {
        button.addEventListener("click", async () => {
          const output = document.getElementById(button.dataset.target);
          button.disabled = true;
          output.textContent = "실시간 도착정보를 조회하고 있습니다.";
          try {
            const query = new URLSearchParams({node:button.dataset.node, route:button.dataset.route});
            const response = await fetch(`/api/data/arrivals?${query.toString()}`);
            const payload = await readApiResponse(response);
            if (!payload.data || !Array.isArray(payload.data.arrivals)) throw new Error("도착정보 응답 형식이 올바르지 않습니다.");
            let scenarios = [];
            try { scenarios = JSON.parse(button.dataset.scenarios || "[]"); } catch (_error) { scenarios = []; }
            output.innerHTML = renderArrivalPayload(payload.data, scenarios);
          } catch (error) {
            output.textContent = error.message;
          } finally {
            button.disabled = false;
          }
        });
      });
    }

    function renderRoadCoverage(paths, routingModel) {
      const unique = new Map();
      for (const path of paths) {
        for (const step of path.steps || []) {
          if (typeof step.routingSource !== "string" || !step.routingSource) continue;
          const key = [step.mode, step.from, step.to, step.routingSource].join("\u001f");
          if (!unique.has(key)) unique.set(key, step);
        }
      }
      if (!unique.size) return "";
      const sourceName = source => ({
        "osrm:foot": "OSRM 보행",
        "osrm:bike": "OSRM 자전거",
        "osrm:driving": "OSRM 자동차",
      })[source] || source;
      const rows = [...unique.values()].map(step => `<tr>
        <td class="road-mode">${escapeHtml(step.mode)}</td>
        <td>${escapeHtml(step.fromName || step.from || "출발지")} → ${escapeHtml(step.toName || step.to || "도착지")}</td>
        <td>${finiteNumber(step.distance).toFixed(4)}km</td>
        <td>${finiteNumber(step.time)}분</td>
        <td class="road-source">${escapeHtml(sourceName(step.routingSource))}</td>
      </tr>`).join("");
      const model = routingModel || {};
      const routedEdges = finiteNumber(model.routedEdges);
      const pruned = finiteNumber(model.prunedFallbackEdges);
      const total = model.strictRoadCoverage === true ? routedEdges + pruned : 0;
      const coverage = total ? ` 캐시 적용 대상 ${routedEdges.toLocaleString()} / ${total.toLocaleString()}개 (${(routedEdges / total * 100).toFixed(1)}%)입니다.` : "";
      return `<div class="road-coverage">
        <h3>실제 도로 적용 상세</h3>
        <p>현재 추천 후보에서 실제 도로 거리와 시간이 계산에 사용된 중복 없는 구간입니다.${coverage} 좌표 형상은 같은 캐시로 지도에 표시합니다.</p>
        <table><thead><tr><th>수단</th><th>구간</th><th>도로 거리</th><th>계산 시간</th><th>출처</th></tr></thead><tbody>${rows}</tbody></table>
      </div>`;
    }

    function shortStopId(value) {
      return String(value || "").replace(/^SEOUL_STOP_/, "");
    }

    function stepPlaceText(step) {
      const fromName = step.fromName || step.from || "출발지";
      const toName = step.toName || step.to || "도착지";
      if (step.mode === "도보" && fromName === toName && step.from && step.to && step.from !== step.to) {
        return `같은 이름의 다른 정류소로 도보 이동 (정류소 ${shortStopId(step.from)} → ${shortStopId(step.to)})`;
      }
      return `${fromName} → ${toName}`;
    }

    function renderHomeWalk(path) {
      const step = (path.steps || []).at(-1);
      if (!step || step.to !== HOME_NODE_ID || step.mode !== "도보" || step.distance <= 0) return "";
      const from = `${encodeURIComponent(step.fromName)},${step.fromLat},${step.fromLng}`;
      const to = `${encodeURIComponent("집")},${step.toLat},${step.toLng}`;
      const url = `https://map.kakao.com/link/by/walk/${from}/${to}`;
      const meters = Math.round(step.distance * 1000).toLocaleString();
      return `<div class="home-walk"><a href="${escapeHtml(url)}" target="_blank" rel="noopener noreferrer">카카오맵에서 집까지 도보 길찾기</a><p>마지막 도보는 직선 약 ${meters}m입니다. 링크를 열면 이 구간의 좌표가 카카오맵에 전달됩니다.</p></div>`;
    }

    function journeyLegs(path) {
      const legs = [];
      for (const [index, step] of (path.steps || []).entries()) {
        const last = legs.at(-1);
        if (last?.mode === "버스" && step.mode === "버스" && step.busBoarding === false
            && last.routeId && last.routeId === step.routeId && last.to === step.from) {
          last.viaStops.push(last.toName || last.to);
          last.to = step.to;
          last.toName = step.toName;
          last.time += finiteNumber(step.time);
          last.cost += finiteNumber(step.cost);
          last.segments += 1;
        } else {
          legs.push({...step, time: finiteNumber(step.time), cost: finiteNumber(step.cost), segments: 1, start: index, viaStops: []});
        }
      }
      return legs;
    }

    function renderSelectedJourney(data, path) {
      const steps = journeyLegs(path).map((leg, index) => {
        const route = leg.routeId ? ` · ${escapeHtml(routeLabel(data, leg.routeId))}` : "";
        const boarding = leg.mode === "버스" && typeof leg.busBoarding === "boolean"
          ? (leg.busBoarding ? " · 새 탑승" : " · 계속 탑승") : "";
        const stops = leg.segments > 1 ? ` · ${leg.segments}개 정류소 구간` : "";
        const via = leg.viaStops.length
          ? `<details class="via-stops"><summary>경유 정류소 ${leg.viaStops.length}곳</summary><ol>${leg.viaStops.map(name => `<li>${escapeHtml(name)}</li>`).join("")}</ol></details>` : "";
        const ticket = leg.bikeAction === "대여" && data.bikeModel?.extendedRentalFare === leg.cost ? " · 2시간권" : "";
        const action = leg.bikeAction ? ` ${escapeHtml(leg.bikeAction)}${ticket}` : "";
        const place = leg.from === leg.to && leg.bikeAction ? leg.fromName : stepPlaceText(leg);
        return `<div class="step${leg.mode === "도보" ? " walk" : ""}"><b>${index + 1}. ${escapeHtml(leg.mode)}${action}${route}</b>
          <div>${escapeHtml(place)}${via}</div><span>${leg.cost.toLocaleString()}원 · ${leg.time}분${boarding}${stops}</span>
          <button type="button" class="ghost map-leg" data-start-step="${leg.start}" data-end-step="${leg.start + leg.segments}" aria-label="${index + 1}번 구간 지도에서 보기">지도에서 보기</button></div>`;
      }).join("");
      return `<h3>이동 순서 · ${escapeHtml(path.label)}</h3><div class="journey-modes">${renderModeBar(path, Boolean(data.timeModel))}</div>${steps || '<div class="step">이미 도착지에 있습니다.</div>'}${renderHomeWalk(path)}`;
    }

    function buildRouteSummary(data, path) {
      const query = data && data.query || {};
      const burden = pathBurden(path);
      const lines = [
        "NightWay 경로 안내",
        `${query.startName || query.start || "출발지"} → ${query.endName || query.end || "도착지"}`,
        `${path.label || "추천 경로"} · ${Number(path.totalCost || 0).toLocaleString()}원 · ${Number(path.totalTime || 0)}분 · 도보 ${burden.walkMinutes}분 · 버스 탑승 ${burden.busBoardings}회 · 환승 ${burden.transfers}회`
      ];
      for (const [index, step] of (path.steps || []).entries()) {
        const route = step.routeId ? ` · ${routeLabel(data, step.routeId)}` : "";
        const wait = Number(step.waitTime) ? ` · 대기 ${Number(step.waitTime)}분` : "";
        lines.push(`${index + 1}. ${step.mode || "이동"}${route} ${stepPlaceText(step)} · ${Number(step.cost || 0).toLocaleString()}원 · ${Number(step.time || 0)}분${wait}`);
      }
      if (query.end === HOME_NODE_ID) lines.push("집까지 도보는 직선 거리 기반 추정입니다.");
      if (data && data.snapshotCompatibility && data.snapshotCompatibility.state === "unverified") {
        lines.push("주의: 이 과거 결과에는 버스 스냅샷 지문이 없어 현재 자료와의 일치 여부를 확인할 수 없습니다.");
      }
      lines.push("공식 정류소·노선 순서 기반 안내입니다. 실시간 도착과 실제 교통 상황은 출발 전에 다시 확인하세요.");
      return lines.join("\\n");
    }

    function renderSnapshotCompatibility(data) {
      const compatibility = data && data.snapshotCompatibility || {};
      if (compatibility.state !== "unverified") return "";
      const currentDate = compatibility.currentSourceDate
        ? ` 현재 자료 기준일은 ${escapeHtml(compatibility.currentSourceDate)}입니다.` : "";
      return `<p class="snapshot-warning"><b>과거 결과 자료 일치 여부 미확인</b><br>이 결과에는 공식 버스 스냅샷 지문이 없어 현재 자료와 같은지 자동 검증할 수 없습니다.${currentDate} 실제 이동 판단에는 새로 탐색한 결과를 사용하세요.</p>`;
    }

    async function copyText(text) {
      if (typeof navigator !== "undefined" && navigator.clipboard && navigator.clipboard.writeText) {
        await navigator.clipboard.writeText(text);
        return;
      }
      if (!document.createElement || !document.body || !document.execCommand) throw new Error("이 브라우저에서는 자동 복사를 지원하지 않습니다.");
      const area = document.createElement("textarea");
      area.value = text;
      area.style.position = "fixed";
      area.style.opacity = "0";
      document.body.appendChild(area);
      area.select();
      const copied = document.execCommand("copy");
      area.remove();
      if (!copied) throw new Error("복사하지 못했습니다.");
    }

    function resultToolbar() {
      return `<div class="result-toolbar" aria-label="경로 결과 활용">
        <button id="mapBtn" type="button" class="ghost" disabled>지도 화면으로</button>
        <button id="copySummaryBtn" type="button" class="ghost">단계별 안내 복사</button>
        <button id="copyLinkBtn" type="button" class="ghost">결과 링크 복사</button>
        <button id="printRouteBtn" type="button" class="ghost">인쇄</button>
        <div id="copyFeedback" class="copy-feedback" aria-live="polite"></div>
      </div>`;
    }

    function bindResultActions(data, paths) {
      const feedback = document.getElementById("copyFeedback");
      paths.forEach((path, index) => document.getElementById(`candidateButton${index}`).addEventListener("click", () => {
        if (index === state.candidateIndex) return;
        state.candidateIndex = index;
        state.mapFocus = null;
        paths.forEach((_, position) => {
          const selected = position === index;
          document.getElementById(`candidateCard${position}`).setAttribute("data-selected", String(selected));
          const control = document.getElementById(`candidateButton${position}`);
          control.setAttribute("aria-pressed", String(selected));
        });
        document.getElementById("selectedJourney").innerHTML = renderSelectedJourney(data, path);
        showSelectedMapLabel(path);
        feedback.textContent = "";
        const frame = document.getElementById("routeMapFrame");
        if (frame?.contentWindow) frame.contentWindow.postMessage({type:"nightway:candidate", index}, location.origin);
      }));
      document.getElementById("selectedJourney").addEventListener("click", event => {
        const button = event.target.closest(".map-leg");
        if (!button || !state.routeId) return;
        state.mapFocus = {type:"nightway:focus-leg", index:state.candidateIndex,
          start:Number(button.dataset.startStep), end:Number(button.dataset.endStep)};
        document.getElementById("mapPanel").scrollIntoView({block:"nearest"});
        const frame = document.getElementById("routeMapFrame");
        if (frame?.contentWindow) frame.contentWindow.postMessage(state.mapFocus, location.origin);
        else showRouteMap();
      });
      document.getElementById("mapBtn").addEventListener("click", () => {
        document.getElementById("mapPanel").scrollIntoView({block:"nearest"});
        if (!document.getElementById("routeMapFrame")) showRouteMap();
      });
      document.getElementById("copySummaryBtn").addEventListener("click", async () => {
        try {
          await copyText(buildRouteSummary(data, paths[state.candidateIndex]));
          feedback.textContent = "선택한 후보의 단계별 안내를 복사했습니다.";
        } catch (error) { feedback.textContent = error.message; }
      });
      document.getElementById("copyLinkBtn").addEventListener("click", async () => {
        try {
          if (!state.routeId || typeof location === "undefined") throw new Error("복사할 저장 결과 링크가 없습니다.");
          const url = new URL(location.href);
          url.search = "";
          url.hash = "";
          url.searchParams.set("route", state.routeId);
          await copyText(url.toString());
          feedback.textContent = "이 결과를 다시 여는 링크를 복사했습니다.";
        } catch (error) { feedback.textContent = error.message; }
      });
      document.getElementById("printRouteBtn").addEventListener("click", () => {
        if (typeof window !== "undefined" && window.print) window.print();
      });
    }

    function renderPaths(data) {
      const paths = data.paths || [];
      const query = data.query || {};
      const hasGoyang = [query.start, query.end].some(id => String(id || "").startsWith(GOYANG_PLACE_PREFIX));
      const localNote = hasGoyang
        ? '<p class="coverage-note">일산 버스·지하철과 일산 지역 자전거 대여소는 비교 범위에 포함돼 있지 않습니다. 연결된 심야버스 정류소에서 택시나 도보로 이어갈 수 있습니다.</p>' : "";
      const modeNote = localNote + renderModeCoverage(data);
      const queryHtml = query.start ? `
        <div class="query">
          <h2>${escapeHtml(query.startName || query.start)} → ${escapeHtml(query.endName || query.end)}</h2>
          예산 ${Number(query.budget || 0).toLocaleString()}원 · 최대 도보 ${Number(query.maxWalkTime || 0)}분
          <a href="#routeForm">조건 수정</a>
        </div>` : "";
      if (!paths.length) {
        document.getElementById("content").className = "";
        document.getElementById("content").innerHTML = queryHtml + modeNote + renderBudgetDecision(data, []);
        document.getElementById("applyMinimumBudget")?.addEventListener("click", () => {
          document.getElementById("budget").value = Number(data.budgetAnalysis.minimumRequiredCost).toLocaleString("ko-KR");
          clearStaleResult();
          return requestRoute();
        });
        return false;
      }
      const candidates = data.paretoPaths || [];
      const decisionPaths = candidates.length ? candidates : paths;
      state.candidateIndex = decisionPaths.reduce((best, path, index) => {
        const previous = decisionPaths[best];
        return path.totalTime < previous.totalTime
          || (path.totalTime === previous.totalTime && path.totalCost < previous.totalCost) ? index : best;
      }, 0);
      const burdens = decisionPaths.map(pathBurden);
      const minimumTransfers = Math.min(...burdens.map(item => item.transfers));
      const paretoNotice = data.paretoSearch
        ? `<p class="hint">비용·시간 추천 후보 ${candidates.length}개 · ${data.paretoSearch.complete ? "현재 그래프에서 탐색 완료" : "탐색 안전 한도 도달: 일부 후보만 표시, 전체 최적 후보 보장 안 됨"}. 비용과 시간을 모두 더 좋게 만들 수 없는 후보입니다. 실제 운행 보장은 아닙니다.</p>` : "";
      const metrics = `
        <div class="summary">
          <div class="metric"><b>${candidates.length ? "추천 선택지" : "비교 결과"}</b><span>${candidates.length || paths.length}개</span></div>
          <div class="metric"><b>최저 비용</b><span>${Math.min(...paths.map(p => p.totalCost)).toLocaleString()}원</span></div>
          <div class="metric"><b>최단 시간</b><span>${Math.min(...paths.map(p => p.totalTime))}분</span></div>
          <div class="metric"><b>최소 환승</b><span>${minimumTransfers ? `${minimumTransfers}회` : "환승 없음"}</span></div>
        </div>`;
      const comparisonPaths = [...paths, ...(data.additionalPaths || [])];
      const rows = comparisonPaths.map(path => `
        <tr>
          <td>${escapeHtml(path.label)}</td>
          <td>${path.totalCost.toLocaleString()}원</td>
          <td>${path.totalTime}분</td>
          <td>${Number(path.totalDistance).toFixed(1)}km</td>
          <td>${path.visitedCount}개</td>
        </tr>`).join("");
      const recommendationRows = candidates.map(path => {
        const burden = pathBurden(path);
        return `<tr><td>${escapeHtml(path.label)}</td><td>${Number(path.totalCost).toLocaleString()}원</td><td>${Number(path.totalTime)}분</td><td>${burden.walkMinutes}분</td><td>${burden.busBoardings}회</td><td>${burden.transfers}회</td></tr>`;
      }).join("");
      const recommendationTable = candidates.length
        ? `<h3 class="section-title">비용·시간 추천 후보 상세</h3><table><thead><tr><th>후보</th><th>비용</th><th>총 시간</th><th>도보</th><th>버스 탑승</th><th>환승</th></tr></thead><tbody>${recommendationRows}</tbody></table>` : "";
      document.getElementById("content").className = "";
      const fareNote = data.fareModel && data.fareModel.version === "bus-boarding-v1"
        ? '<p class="hint">버스는 같은 노선의 연속 탑승에 한 번 과금합니다. 노선 변경·재탑승은 다시 과금하며, 환승 할인은 아직 반영하지 않습니다.</p>' : "";
      const dataNote = data.dataModel
        ? '<p class="hint">서울시 공식 정류소·노선 순서 기반 정적 탐색입니다. 정류소 간 이동시간은 추정값이고 버스 대기시간·실시간 지연·교통 상황은 반영하지 않습니다.</p>' : "";
      const altNote = data.altSearch
        ? `<p class="hint">ALT는 기준점 ${Number((data.altSearch.landmarks || []).length)}개의 시간 정보를 미리 계산해 탐색합니다. 최초 준비 ${Number(data.altSearch.preprocessingUs).toLocaleString()}µs는 검색 시간과 별도이며, 현재 웹 요청마다 다시 준비합니다. Dijkstra 최단시간 결과와 비용·시간 일치를 확인했습니다. 작은 그래프에서는 더 빠르지 않을 수 있습니다.</p>` : "";
      const candidateCards = `<h3 class="result-heading">추천 경로 ${decisionPaths.length}개</h3><div class="candidate-grid">${renderCandidateCards(decisionPaths, finiteNumber(query.budget), state.candidateIndex)}</div>`;
      const budgetDecision = renderBudgetDecision(data, decisionPaths);
      const visuals = `<div class="visual-grid">
        <div class="viz-panel"><h3>비용 시간 Pareto 지도</h3><p>왼쪽 위에 가까울수록 저렴하고 빠릅니다. 서로 한쪽 장점이 남는 후보만 비교합니다.</p>${renderParetoScatter(decisionPaths)}</div>
        <div class="viz-panel"><h3>알고리즘 탐색량</h3><p>막대는 확장한 탐색 상태 수입니다. 같은 답을 더 적게 탐색했는지 비교합니다.</p>${renderAlgorithmBars(comparisonPaths)}</div>
      </div>`;
      const homeNote = query.end === HOME_NODE_ID
        ? '<p class="hint">집까지의 추정 도보는 총 소요시간과 최대 도보시간에 포함됩니다.</p>' : "";
      const snapshotNote = data.snapshotCompatibility?.state === "current"
        ? '<p class="hint">버스 스냅샷 일치 확인</p>' : "";
      const service = renderOfficialServiceWindows(data) + renderLiveArrivalPanel(data, decisionPaths);
      document.getElementById("content").innerHTML = `${queryHtml}${modeNote}${homeNote}${renderSnapshotCompatibility(data)}${candidateCards}
        <div class="journey-nav">${resultToolbar()}</div>
        <div id="selectedJourney" class="path-detail" aria-live="polite">${renderSelectedJourney(data, decisionPaths[state.candidateIndex])}</div>
        ${service ? `<details class="route-insights"><summary>운행시간과 도착 정보</summary>${service}</details>` : ""}
        <details class="route-insights"><summary>탐색 분석과 데이터</summary>
          ${budgetDecision}${metrics}${visuals}${renderTrustPanel(data, decisionPaths)}${renderRoadCoverage(decisionPaths, data.routingModel)}${snapshotNote}${dataNote}${fareNote}${paretoNotice}${recommendationTable}
          <h3 class="section-title">알고리즘 비교 실험 원자료</h3>${altNote}<table>
          <thead><tr><th>알고리즘</th><th>비용</th><th>시간</th><th>거리</th><th>확장 라벨</th></tr></thead><tbody>${rows}</tbody>
        </table></details>`;
      showSelectedMapLabel(decisionPaths[state.candidateIndex]);
      bindResultActions(data, decisionPaths);
      bindArrivalActions();
      return true;
    }

    async function requestRoute() {
      if (!state.backendReady || !state.start || !state.end || state.routePending) {
        updateRouteButton();
        return;
      }
      const limits = {};
      for (const [id, label] of [["budget", "예산"], ["maxWalk", "최대 도보시간"]]) {
        const field = document.getElementById(id);
        const raw = String(field.value).trim();
        const value = id === "budget" ? parseBudget(raw) : Number(raw);
        if (!raw || !Number.isInteger(value) || value < 0 || value > 2_147_483_647) {
          clearStaleResult();
          document.getElementById("formError").textContent = id === "budget"
            ? "내 이동 예산을 0원 이상 입력하세요." : `${label}을 0 이상의 정수로 입력하세요.`;
          setStatus("입력 확인");
          field.focus();
          return;
        }
        limits[id] = value;
      }
      const requestRevision = state.revision;
      state.routePending = true;
      state.routeId = null;
      state.mapFocus = null;
      updateRouteButton();
      setStatus("탐색 중");
      document.getElementById("content").className = "empty";
      document.getElementById("content").textContent = "현재 조건으로 경로를 탐색하는 중입니다.";
      document.getElementById("budget").value = limits.budget.toLocaleString("ko-KR");
      restoreOverview();
      try {
        const res = await fetch("/api/route", {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({
            start: state.start.id,
            ...(state.end.home ? {home: state.end.home} : {end: state.end.id}),
            multimodal: document.getElementById("tripModes").value !== "bus",
            allowBike: document.getElementById("tripModes").value !== "bus-taxi",
            ...limits
          })
        });
        const payload = await readApiResponse(res);
        if (requestRevision !== state.revision) return;
        const hasPaths = renderPaths(payload.data);
        finishRoute(payload, hasPaths);
      } catch (error) {
        if (requestRevision !== state.revision) return;
        document.getElementById("content").className = "empty";
        document.getElementById("content").textContent = error.message;
        setStatus("오류");
      } finally {
        state.routePending = false;
        updateRouteButton();
      }
    }

    function showSelectedMapLabel(path) {
      document.getElementById("mapContext").textContent = `${path.label} · ${path.totalTime}분 · ${Number(path.totalCost).toLocaleString()}원`;
    }

    function finishRoute(payload, hasPaths) {
      state.routeId = hasPaths ? payload.routeId : null;
      updateMapButton();
      setStatus(hasPaths ? "경로 준비 완료" : "경로 없음");
      const results = document.getElementById("content");
      results.focus({preventScroll:true});
      results.scrollIntoView({block:"start"});
      if (hasPaths) {
        rememberRoute(payload.data, payload.routeId);
        showRouteMap();
      } else restoreOverview();
    }

    async function requestDemo(query, allModes = false) {
      if (!state.backendReady || state.routePending) return;
      applyQueryToForm({query});
      if (allModes) document.getElementById("tripModes").value = "all";
      clearStaleResult();
      await requestRoute();
    }

    function switchToOfflineMap(frame, reason = "") {
      if (!frame || frame !== document.getElementById("routeMapFrame") || frame.dataset.mapStyle !== "online") return;
      document.getElementById("mapStyle").value = "schematic";
      return showRouteMap(reason);
    }

    function useRoadMap(reason) {
      const control = document.getElementById("mapStyle");
      if (control.value !== "kakao") return;
      control.value = "online";
      if (state.routeId) return showRouteMap(reason);
      restoreOverview();
      document.getElementById("mapHint").textContent = reason;
    }

    async function showRouteMap(note = "") {
      const routeId = state.routeId;
      if (!routeId) return;
      if (state.mapPending) {
        state.queuedMapNote = note;
        return;
      }
      const mapControl = document.getElementById("mapStyle");
      const mapStyle = mapControl.value;
      const shown = document.getElementById("routeMapFrame");
      if (shown?.dataset?.routeId === routeId && shown.dataset.mapStyle === mapStyle) return;
      const revision = state.revision;
      state.mapPending = true;
      setStatus("지도 생성 중");
      try {
        const res = await fetch("/api/visualize", {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ routeId, mapStyle, candidate: state.candidateIndex })
        });
        if (mapStyle === "kakao" && res.status === 503 && revision === state.revision && routeId === state.routeId) {
          useRoadMap("카카오맵 설정을 확인할 수 없어 도로 지도를 표시합니다.");
          return;
        }
        const payload = await readApiResponse(res);
        if (revision !== state.revision || routeId !== state.routeId || mapStyle !== mapControl.value) return;

        const slot = document.getElementById("mapSlot");
        slot.textContent = "";
        if (note) {
          const message = document.createElement("p");
          message.className = "empty map-message";
          message.setAttribute("role", "status");
          message.textContent = note;
          slot.appendChild(message);
        }
        const frame = document.createElement("iframe");
        frame.id = "routeMapFrame";
        frame.dataset.routeId = routeId;
        frame.dataset.mapStyle = payload.mapStyle;
        frame.src = `${payload.mapUrl}?t=${Date.now()}&candidate=${state.candidateIndex}`;
        frame.title = {online:"NightWay 도로 지도 및 위성사진", kakao:"NightWay 카카오맵",
          schematic:"NightWay 오프라인 위치 개략도"}[payload.mapStyle];
        frame.addEventListener("load", () => {
          if (frame !== document.getElementById("routeMapFrame")) return;
          if (payload.mapStyle === "online" && !frame.contentWindow?.L) {
            switchToOfflineMap(frame, "온라인 배경지도를 불러오지 못해 오프라인 경로도를 표시합니다.");
          } else {
            frame.contentWindow?.postMessage({type:"nightway:candidate", index:state.candidateIndex}, location.origin);
            if (state.mapFocus) frame.contentWindow?.postMessage(state.mapFocus, location.origin);
          }
        });
        slot.appendChild(frame);
        setStatus("지도 완료");
      } catch (error) {
        if (revision !== state.revision || routeId !== state.routeId || mapStyle !== mapControl.value) return;
        const slot = document.getElementById("mapSlot");
        slot.textContent = "";
        const message = document.createElement("div");
        message.className = "empty";
        message.textContent = error.message;
        slot.appendChild(message);
        setStatus("오류");
      } finally {
        state.mapPending = false;
        updateMapButton();
        if (state.queuedMapNote !== null) {
          const queuedNote = state.queuedMapNote;
          state.queuedMapNote = null;
          showRouteMap(queuedNote);
        }
      }
    }

    document.getElementById("routeForm").addEventListener("submit", event => {
      event.preventDefault();
      return requestRoute();
    });
    document.getElementById("demoCompare").addEventListener("click", () => requestDemo(DEMO_COMPARE));
    document.getElementById("demoHome").addEventListener("click", () => requestDemo(DEMO_HOME));
    document.getElementById("demoModes").addEventListener("click", () => requestDemo(DEMO_MODES, true));
    document.getElementById("demoGoyang").addEventListener("click", () => requestDemo(DEMO_GOYANG, true));
    document.getElementById("demoGoyangBudget").addEventListener("click", () => requestDemo(DEMO_GOYANG_BUDGET, true));
    for (const amount of DEMO_BUDGETS) {
      document.getElementById(`demoBudget${amount}`).addEventListener("click", () => {
        document.getElementById("budget").value = amount.toLocaleString("ko-KR");
        clearStaleResult();
        return requestRoute();
      });
    }
    for (const amount of BUDGET_PRESETS) {
      document.getElementById(`budgetPreset${amount}`).addEventListener("click", () => {
        document.getElementById("budget").value = amount.toLocaleString("ko-KR");
        clearStaleResult();
      });
    }
    document.getElementById("budget").addEventListener("input", clearStaleResult);
    document.getElementById("maxWalk").addEventListener("input", clearStaleResult);
    document.getElementById("tripModes").addEventListener("change", clearStaleResult);
    document.getElementById("destinationType").addEventListener("change", event => {
      const home = event.target.value === "home";
      cancelLookup("end");
      setDestinationType(home);
      state.end = null;
      showSelectedStop("end");
      if (home) updateHomeDestination();
      clearStaleResult();
    });
    document.getElementById("homeCoordinates").addEventListener("input", () => {
      updateHomeDestination();
      clearStaleResult();
    });
    document.getElementById("mapStyle").addEventListener("change", () => {
      state.mapFocus = null;
      if (state.routeId) showRouteMap();
      else restoreOverview();
    });
    document.getElementById("swapBtn").addEventListener("click", () => {
      if (!state.start || !state.end || state.end.home || state.routePending) return;
      [state.start, state.end] = [state.end, state.start];
      for (const target of ["start", "end"]) {
        showSelectedStop(target);
      }
      clearStaleResult();
      setStatus("출발 도착 교환됨");
    });
    document.getElementById("loadRecentBtn").addEventListener("click", () => {
      loadSavedRoute(document.getElementById("recentRoutes").value);
    });
    bindSearch("startSearch", "start");
    bindSearch("endSearch", "end");
    renderRouteHistory();

    if (typeof location !== "undefined") {
      window.addEventListener("message", event => {
        if (event.origin !== location.origin) return;
        const frame = document.getElementById("routeMapFrame");
        if (event.source === frame?.contentWindow && event.data === "nightway:tile-error") {
          switchToOfflineMap(frame, "온라인 배경지도를 불러오지 못해 오프라인 경로도를 표시합니다.");
        }
        const overview = document.getElementById("overviewMap");
        if (event.data === "nightway:kakao-unavailable"
            && [frame, overview].some(map => map?.dataset.mapStyle === "kakao" && map.contentWindow === event.source)) {
          useRoadMap("카카오맵을 불러오지 못해 도로 지도를 표시합니다.");
        }
      });
      loadDataStatus();
      const launch = new URLSearchParams(location.search);
      const savedRoute = launch.get("route");
      if (savedRoute) loadSavedRoute(savedRoute);
      else if (launch.get("autorun") === "1") requestRoute();
    }
  </script>
</body>
</html>
"""


if __name__ == "__main__":
    os.chdir(ROOT)
    app.run(host="127.0.0.1", port=5000, debug=False)
