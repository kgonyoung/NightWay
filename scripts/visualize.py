import argparse
import html
import json
import os
from pathlib import Path
import sys

import folium
import matplotlib
from branca.element import MacroElement, Template
from bus_route_shapes import ShapeApiError, bus_step_geometry, load_shape_cache
from data_validation import validate_bus
from schematic_map import draw_schematic_map, coordinate
from result_validation import validate_results

if os.environ.get("NIGHTWAY_SHOW_PLOT") != "1":
    matplotlib.use("Agg")

import matplotlib.pyplot as plt
from matplotlib import font_manager

_fonts = {font.name for font in font_manager.fontManager.ttflist}
matplotlib.rc("font", family=next((name for name in ("Malgun Gothic", "NanumGothic", "Noto Sans CJK KR") if name in _fonts), "DejaVu Sans"))
matplotlib.rc("axes", unicode_minus=False)

MODE_COLORS = {
    "도보":   "#4CAF50",
    "버스":   "#2196F3",
    "택시":   "#FF5722",
    "따릉이": "#9C27B0",
}

PATH_COLORS = ["#E53935", "#1E88E5", "#43A047", "#FB8C00"]
ROOT = Path(__file__).resolve().parents[1]

def load_results(json_path="output/results.json"):
    json_path = Path(json_path)
    if json_path != Path("-") and not json_path.exists():
        print(f"⚠️  {json_path} 없음 — C++을 먼저 실행하세요: ./nightway")
        return None
    try:
        if json_path == Path("-"):
            data = json.load(sys.stdin)
        else:
            with json_path.open("r", encoding="utf-8") as f:
                data = json.load(f)
    except (OSError, json.JSONDecodeError) as exc:
        print(f"⚠️  결과 파일을 읽을 수 없습니다: {exc}")
        return None
    try:
        validate_results(data)
    except ValueError as error:
        print(f"⚠️  결과 파일 검증 실패: {error}")
        return None
    return data

def display_paths(data):
    return data.get("paretoPaths") or data.get("paths", [])


def extract_nodes(data):
    nodes = {}
    for path in display_paths(data):
        for step in path["steps"]:
            nodes[step["from"]] = {"name": step["fromName"], "lat": step["fromLat"], "lng": step["fromLng"]}
            nodes[step["to"]]   = {"name": step["toName"],   "lat": step["toLat"],   "lng": step["toLng"]}
    return nodes

# =====================
# 배경지도 타일 주소
# =====================
def eox_wmts_tiles(layer, image_format):
    return (f"https://tiles.maps.eox.at/wmts?layer={layer}&style=default"
            f"&tilematrixset=GoogleMapsCompatible&Service=WMTS&Request=GetTile"
            f"&Version=1.0.0&Format={image_format}"
            "&TileMatrix={z}&TileCol={x}&TileRow={y}")


def routed_step_coords(step):
    geometry = step.get("geometry") or step.get("displayGeometry")
    if not geometry:
        return None
    if not isinstance(geometry, list) or len(geometry) < 2:
        raise ValueError("Invalid cached route geometry")
    result = []
    for point in geometry:
        if not isinstance(point, list) or len(point) != 2:
            raise ValueError("Invalid cached route geometry point")
        lat, lng = coordinate(point[0], point[1])
        result.append([lat, lng])
    return result


def load_bus_data_for_map():
    bus_value = os.environ.get("NIGHTWAY_BUS_DATA", "data/nightbus_official.json")
    bus_path = Path(bus_value)
    if not bus_path.is_absolute():
        bus_path = ROOT / bus_path
    try:
        return validate_bus(json.loads(bus_path.read_text(encoding="utf-8")))
    except (OSError, json.JSONDecodeError, KeyError, TypeError, ValueError):
        return None


def load_bus_shape_cache_for_map(bus_data):
    """Load only a cache that exactly matches the active official snapshot."""
    shape_value = os.environ.get("NIGHTWAY_BUS_SHAPE_CACHE", "data/bus_route_shapes.json")
    shape_path = Path(shape_value)
    if not shape_path.is_absolute():
        shape_path = ROOT / shape_path
    if bus_data is None or not shape_path.is_file():
        return None
    try:
        return load_shape_cache(shape_path, bus_data)
    except (OSError, json.JSONDecodeError, KeyError, TypeError, ValueError, ShapeApiError) as error:
        print(f"  ⚠️ 공식 버스 노선형상 캐시를 사용하지 않습니다: {error}")
        return None

# =====================
# 1. folium 지도 시각화
# =====================
def draw_map(data, output_path="output/map.html", style="schematic"):
    if style == "schematic":
        return draw_schematic_map(data, output_path)
    if style == "kakao":
        from kakao_map import render_kakao_map

        endpoints, candidates = kakao_route_layers(data)
        output_path = Path(output_path)
        output_path.parent.mkdir(parents=True, exist_ok=True)
        output_path.write_text(render_kakao_map(endpoints, candidates), encoding="utf-8")
        return True
    if style != "online":
        raise ValueError("Unknown map style")
    return draw_folium_map(data, output_path)


def step_endpoints(step):
    return [[step["fromLat"], step["fromLng"]], [step["toLat"], step["toLng"]]]


def step_geometry(step, bus_shape_cache):
    official = bus_step_geometry(step, bus_shape_cache) if bus_shape_cache else None
    return official or routed_step_coords(step), bool(official)


def kakao_route_layers(data):
    bus_data = load_bus_data_for_map()
    bus_shapes = load_bus_shape_cache_for_map(bus_data)
    route_names = {route["id"]: route["name"] for route in (bus_data or {}).get("routes", [])}
    paths = display_paths(data)
    query = data.get("query", {})
    first_steps = next((path["steps"] for path in paths if path.get("steps")), [])
    endpoints = []
    for kind, label, step in (("start", "출발", first_steps[:1]), ("end", "도착", first_steps[-1:])):
        lat, lng = query.get(f"{kind}Lat"), query.get(f"{kind}Lng")
        name = query.get(f"{kind}Name", label)
        if (lat is None or lng is None) and step:
            prefix = "from" if kind == "start" else "to"
            lat, lng, name = (step[0][prefix + suffix] for suffix in ("Lat", "Lng", "Name"))
        if lat is not None and lng is not None:
            endpoints.append({"kind": kind, "label": label, "name": name, "point": [lat, lng]})
    if len(endpoints) == 2 and endpoints[0]["point"] == endpoints[1]["point"]:
        endpoints.pop()
        endpoints[0]["label"] = "출발·도착"

    candidates = []
    for path in paths:
        steps = []
        for step in path.get("steps", []):
            mode = step["mode"]
            origin, destination = step_endpoints(step)
            geometry, _ = step_geometry(step, bus_shapes)
            point_only = step.get("bikeAction") in ("대여", "반납")
            service = route_names.get(step.get("routeId")) or step.get("bikeAction")
            label = f"{mode} {service}" if service else mode
            steps.append({
                "from": origin, "to": destination, "geometry": geometry,
                "color": MODE_COLORS.get(mode, "#888888"), "walk": mode == "도보",
                "pointOnly": point_only, "showStops": mode == "버스" or not geometry,
                "detail": f"{label} · {step['fromName']} → {step['toName']} · {step['time']}분 · {step['cost']:,}원",
            })
        candidates.append(steps)
    return endpoints, candidates


def create_online_map(center, zoom=12):
    m = folium.Map(location=center, zoom_start=zoom, tiles=None, control_scale=True,
                   scroll_wheel_zoom=False, zoom_snap=0.5)
    road_map = folium.FeatureGroup(name="도로 지도", overlay=False).add_to(m)
    streets = folium.TileLayer(
        tiles="https://tiles.osm.kr/hot/{z}/{x}/{y}.png",
        attr='&copy; <a href="https://www.openstreetmap.org/copyright">OpenStreetMap 기여자</a> · '
             '<a href="https://tiles.osm.kr/">오픈스트리트맵 한국</a>',
        control=False,
        max_native_zoom=19,
    ).add_to(road_map)
    backup_streets = folium.TileLayer(
        tiles=eox_wmts_tiles("osm_3857", "image/png"),
        attr='Data &copy; <a href="https://www.openstreetmap.org/copyright">OpenStreetMap contributors</a> · '
             'Rendering &copy; <a href="https://maps.eox.at/">EOX</a> and <a href="https://mapserver.org/">MapServer</a>',
        control=False,
        show=False,
        max_native_zoom=16,
    ).add_to(road_map)
    satellite = folium.TileLayer(
        tiles=eox_wmts_tiles("s2cloudless-2024_3857", "image/jpeg"),
        attr='<a href="https://cloudless.eox.at/">EOxCloudless</a> by '
             '<a href="https://eox.at/">EOX IT Services GmbH</a> (Contains modified Copernicus Sentinel data 2024) · '
             '<a href="https://creativecommons.org/licenses/by-nc-sa/4.0/">CC BY-NC-SA 4.0</a>',
        name="위성사진",
        show=False,
        max_native_zoom=14,
    ).add_to(m)
    return m, (road_map, streets, backup_streets, satellite)


def render_overview_map():
    m, base_layers = create_online_map([37.562, 126.988], zoom=12)
    configure_online_map(m, base_layers, [])
    return m.get_root().render()


def draw_folium_map(data, output_path="output/map.html"):
    paths = display_paths(data)
    if not paths:
        print("⚠️  지도에 표시할 경로가 없습니다.")
        return False

    nodes = extract_nodes(data)
    lats = [n["lat"] for n in nodes.values()]
    lngs = [n["lng"] for n in nodes.values()]
    for path in paths:
        for step in path.get("steps", []):
            for lat, lng in routed_step_coords(step) or []:
                lats.append(lat)
                lngs.append(lng)
    query = data.get("query", {})
    for prefix in ("start", "end"):
        lat = query.get(f"{prefix}Lat")
        lng = query.get(f"{prefix}Lng")
        if isinstance(lat, (int, float)) and isinstance(lng, (int, float)):
            lats.append(lat)
            lngs.append(lng)

    if not lats or not lngs:
        print("⚠️  지도 중심을 계산할 좌표가 없습니다.")
        return False

    center = [sum(lats)/len(lats), sum(lngs)/len(lngs)]
    m, base_layers = create_online_map(center)
    if min(lats) != max(lats) or min(lngs) != max(lngs):
        m.fit_bounds(
            [[min(lats), min(lngs)], [max(lats), max(lngs)]],
            padding=(48, 48),
        )
    bus_data = load_bus_data_for_map()
    bus_shape_cache = load_bus_shape_cache_for_map(bus_data)
    route_names = {route["id"]: route["name"] for route in (bus_data or {}).get("routes", [])}
    official_bus_segments = 0
    fallback_bus_segments = 0
    candidate_layers = []
    candidate_gaps = []
    candidate_step_bounds = []
    display_only = False

    for i, path in enumerate(paths):
        label  = path["label"]
        algo   = path.get("algo", "")

        arrival=(f' · 대기 {path["totalWaitTime"]}분 · 도착 {path["arrivalTime"]}' if data.get("timeModel") else "")
        fg = folium.FeatureGroup(name=str(label)+arrival, show=(i == 0), control=False)
        outline_group = folium.FeatureGroup(control=False).add_to(fg)
        stop_ids = set()
        missing_stops = {}
        gaps = 0
        step_bounds = []

        for step in path.get("steps", []):
            road_coords, has_official_shape = step_geometry(step, bus_shape_cache)
            points = [*step_endpoints(step), *(road_coords or [])]
            latitudes, longitudes = zip(*points)
            step_bounds.append([[min(latitudes), min(longitudes)], [max(latitudes), max(longitudes)]])
            if step["mode"] == "버스":
                stop_ids.update((step["from"], step["to"]))
            color = MODE_COLORS.get(step["mode"], "#888888")
            dash = "6 8" if step["mode"] == "도보" or algo == "astar" else None
            service = str(step.get("routeId", ""))
            service = "시연 연결" if service.startswith("DEMO_") else route_names.get(service, service)
            mode_label = html.escape(str(step["mode"]))
            if step.get("bikeAction"):
                mode_label += " " + html.escape(str(step["bikeAction"]))
            if service:
                mode_label += " " + html.escape(service)
            if step["mode"] == "버스" and isinstance(step.get("busBoarding"), bool):
                mode_label += " 새 탑승" if step["busBoarding"] else " 계속 탑승"
            timing_text=(f' (이동 {step["travelTime"]} + 대기 {step["waitTime"]}분)'
                         if data.get("timeModel") else "")

            print(f"  📍 경로선: {step['fromName']} → {step['toName']} [{step['mode']}]")
            if step.get("bikeAction") in ("대여", "반납"):
                folium.CircleMarker(
                    location=[step["fromLat"], step["fromLng"]],
                    radius=6,
                    color=color,
                    weight=2,
                    fill=True,
                    fill_color="#FFFFFF",
                    fill_opacity=1,
                    tooltip=(
                        f"[{html.escape(str(label))}] {mode_label} | "
                        f"{step['cost']:,}원 | {step['time']}분{timing_text}"
                    ),
                ).add_to(fg)
                continue

            step_info = (
                f"{mode_label} · {html.escape(str(step['fromName']))} → {html.escape(str(step['toName']))}"
                f"<br>{step['time']}분{timing_text} · {step['cost']:,}원"
            )
            if has_official_shape:
                official_bus_segments += 1
            if not road_coords:
                if step["mode"] == "버스":
                    fallback_bus_segments += 1
                gaps += 1
                stop_ids.update((step["from"], step["to"]))
                missing_stops[step["from"]] = f"{step_info}<br>도로 경로 미확인"
                continue
            if step.get("displayGeometry") and not step.get("geometry"):
                display_only = True
                step_info += "<br>지도 표시용 도로 경로 · 시간은 탐색 추정치"

            # A white outline keeps the route visible over imagery and road tiles.
            outline = folium.PolyLine(road_coords, color="#ffffff", weight=10, opacity=.95,
                                      dash_array=dash).add_to(outline_group)
            outline.options["interactive"] = False
            folium.PolyLine(
                locations=road_coords,
                color=color,
                weight=6,
                opacity=1,
                dash_array=dash,
                popup=folium.Popup(step_info, max_width=280),
            ).add_to(fg)

        stops_to_draw = (stop_ids - {query.get("start"), query.get("end")}) | missing_stops.keys()
        for stop_id in sorted(stops_to_draw):
            node = nodes.get(stop_id)
            if node is None:
                continue
            name = html.escape(str(node["name"]))
            folium.CircleMarker(
                location=[node["lat"], node["lng"]], radius=4,
                color="#2063b8", weight=2, fill=True, fill_color="#ffffff", fill_opacity=1,
                tooltip=name, popup=folium.Popup(missing_stops.get(stop_id, f"<b>{name}</b>"), max_width=260),
            ).add_to(fg)
        fg.add_to(m)
        candidate_layers.append(fg)
        candidate_gaps.append(gaps)
        candidate_step_bounds.append(step_bounds)

    # 출발/도착 마커
    first_steps = next((path.get("steps", []) for path in paths if path.get("steps")), [])
    start_location = None
    end_location = None
    start_name = query.get("startName", query.get("start", "출발지"))
    end_name = query.get("endName", query.get("end", "도착지"))

    if isinstance(query.get("startLat"), (int, float)) and isinstance(query.get("startLng"), (int, float)):
        start_location = [query["startLat"], query["startLng"]]
    elif first_steps:
        start_location = [first_steps[0]["fromLat"], first_steps[0]["fromLng"]]
        start_name = first_steps[0]["fromName"]

    if isinstance(query.get("endLat"), (int, float)) and isinstance(query.get("endLng"), (int, float)):
        end_location = [query["endLat"], query["endLng"]]
    elif first_steps:
        end_location = [first_steps[-1]["toLat"], first_steps[-1]["toLng"]]
        end_name = first_steps[-1]["toName"]

    endpoints = [(start_location, start_name, "출발", "#1656ad"), (end_location, end_name, "도착", "#b52f47")]
    if start_location and start_location == end_location:
        endpoints = [(start_location, start_name, "출발·도착", "#1656ad")]
    for location, name, label, color in endpoints:
        if location:
            folium.Marker(
                location=location,
                popup=folium.Popup(f"<b>{label}</b><br>{html.escape(str(name))}", max_width=240),
                tooltip=label,
                icon=folium.DivIcon(
                    html=f'<span class="route-pin" style="background:{color}">{label}</span>',
                    icon_size=(64, 35), icon_anchor=(32, 35),
                ),
            ).add_to(m)
    configure_online_map(m, base_layers, candidate_layers, candidate_gaps, candidate_step_bounds)

    add_route_legend(m, data, query, paths, official_bus_segments, fallback_bus_segments, display_only)
    output_path = Path(output_path)
    output_path.parent.mkdir(parents=True, exist_ok=True)
    m.save(str(output_path))
    print(f"✅ 지도 저장: {output_path}")
    return True


def configure_online_map(m, base_layers, candidate_layers, gaps=(), step_bounds=()):
    folium.LayerControl(collapsed=False).add_to(m)
    map_events = MacroElement()
    map_events.road_map, map_events.street_layer, map_events.backup_street_layer, map_events.satellite_layer = base_layers
    map_events.candidates = candidate_layers
    map_events.gaps = list(gaps)
    map_events.step_bounds = list(step_bounds)
    map_events._template = Template("""
    {% macro script(this, kwargs) %}
    (function() {
        const map = {{ this._parent.get_name() }};
        const roadMap = {{ this.road_map.get_name() }};
        const satellite = {{ this.satellite_layer.get_name() }};
        const streets = {{ this.street_layer.get_name() }};
        const backupStreets = {{ this.backup_street_layer.get_name() }};
        const status = document.getElementById('nightway-basemap-status');
        const coverage = document.getElementById('nightway-road-coverage');
        const gaps = {{ this.gaps | tojson }};
        const stepBounds = {{ this.step_bounds | tojson }};
        const candidates = [{% for layer in this.candidates %}{{ layer.get_name() }},{% endfor %}];
        const picker = document.getElementById('nightway-candidate');
        let activeCandidate = 0;
        function updateCoverage() {
            const count = gaps[activeCandidate];
            coverage.textContent = count ? `도로 경로를 확인하지 못한 ${count}개 구간은 지점만 표시합니다.` : '';
        }
        function showCandidate(index) {
            if (!Number.isInteger(index) || !candidates[index] || activeCandidate === index) return;
            map.closePopup();
            map.removeLayer(candidates[activeCandidate]);
            candidates[index].addTo(map);
            activeCandidate = index;
            updateCoverage();
            if (picker) picker.value = String(index);
        }
        const selected = new URLSearchParams(window.location.search).get('candidate');
        updateCoverage();
        if (/^[0-9]+$/.test(selected || '')) showCandidate(Number(selected));
        if (picker) {
            picker.parentElement.hidden = window.parent !== window;
            picker.addEventListener('change', () => showCandidate(Number(picker.value)));
        }
        if (window.parent !== window) window.addEventListener('message', event => {
            if (event.origin !== window.location.origin || event.source !== window.parent) return;
            const message = event.data;
            if (message?.type === 'nightway:candidate') showCandidate(message.index);
            if (message?.type === 'nightway:focus-leg' && message.index === activeCandidate) {
                const bounds = stepBounds[activeCandidate];
                const {start, end} = message;
                if (!bounds || !Number.isInteger(start) || !Number.isInteger(end) || start < 0 || end <= start || end > bounds.length) return;
                map.closePopup();
                map.fitBounds(bounds.slice(start, end).flat(), {padding:[48, 48], maxZoom:16});
            }
        });
        function onTileLoadFailure(layer, handleFailure) {
            let loaded = 0;
            let failed = 0;
            layer.on('loading', function () { loaded = 0; failed = 0; });
            layer.on('tileload', function () { loaded++; });
            layer.on('tileerror', function () { failed++; });
            layer.on('load', function () {
                if (map.hasLayer(layer) && failed > loaded) handleFailure();
            });
        }
        map.on('baselayerchange', function () { status.textContent = ''; });
        onTileLoadFailure(streets, function () {
            roadMap.removeLayer(streets);
            roadMap.addLayer(backupStreets);
            status.textContent = '보조 도로 지도를 표시합니다.';
        });
        onTileLoadFailure(satellite, function () {
            map.removeLayer(satellite);
            roadMap.addTo(map);
            status.textContent = '위성사진을 불러오지 못해 도로 지도를 표시합니다.';
        });
        onTileLoadFailure(backupStreets, function () {
            status.textContent = '도로 지도를 불러오지 못했습니다. 위성사진으로 전환할 수 있습니다.';
            if (candidates.length && window.parent !== window) window.parent.postMessage('nightway:tile-error', window.location.origin);
        });
    })();
    {% endmacro %}
    """)
    map_events.add_to(m)
    options = "".join(f'<option value="{index}">{html.escape(layer.layer_name)}</option>'
                      for index, layer in enumerate(candidate_layers))
    picker = ('<label id="nightway-picker">경로 <select id="nightway-candidate">'
              + options + '</select></label>') if len(candidate_layers) > 1 else ""
    m.get_root().html.add_child(folium.Element(f"""
    <style>
        .leaflet-control-layers-expanded {{border:1px solid #c7d0dc!important;border-radius:10px;
            padding:6px 9px;color:#17253a;font:600 13px/1.4 system-ui,sans-serif;
            box-shadow:0 2px 9px #16283c25}}
        .leaflet-control-layers label {{display:flex;align-items:center;gap:6px;min-height:28px;cursor:pointer}}
        #nightway-picker {{position:fixed;top:8px;left:50px;z-index:998;padding:6px 8px;
            background:white;border:1px solid #c7d0dc;border-radius:8px;font:12px system-ui}}
        #nightway-picker select {{max-width:min(48vw,235px);font:inherit}}
        #nightway-basemap-status {{position:fixed;top:52px;left:50%;transform:translateX(-50%);
            z-index:998;margin:0;background:#fff;border-radius:8px;font:12px/1.7 system-ui;color:#23344a}}
        #nightway-basemap-status:not(:empty) {{padding:5px 8px}}
        #nightway-road-coverage {{position:fixed;bottom:29px;right:8px;z-index:998;max-width:62vw;
            margin:0;background:white;border-radius:8px;font:12px/1.45 system-ui;color:#23344a}}
        #nightway-road-coverage:not(:empty) {{padding:5px 8px}}
        .route-pin {{position:absolute;left:50%;transform:translateX(-50%);white-space:nowrap;padding:4px 9px;
            border-radius:13px;color:#fff;border:2px solid white;box-shadow:0 1px 5px #10203360;
            font:700 12px/1.3 system-ui,sans-serif}}
        .route-pin::after {{content:'';position:absolute;top:100%;left:50%;transform:translateX(-50%);
            border:6px solid transparent;border-top-color:#fff}}
    </style>
    {picker}
    <p id="nightway-basemap-status" role="status"></p>
    <p id="nightway-road-coverage" role="status"></p>
    """))


def add_route_legend(m, data, query, paths, official_bus_segments, fallback_bus_segments, display_only):
    path_style_legend = (
        "경로선을 누르면 구간별 이동 정보를 볼 수 있습니다."
        if data.get("paretoPaths")
        else "<b>알고리즘 선</b><br>실선: Dijkstra · 점선: A*"
    )
    routing_model = data.get("routingModel")
    has_routed_edges = (
        isinstance(routing_model, dict)
        and isinstance(routing_model.get("routedEdges"), int)
        and routing_model["routedEdges"] > 0
    )
    if official_bus_segments:
        bus_accuracy_note = (
            f"버스 {official_bus_segments}개 표시 구간: 서울시 공식 노선경로 형상(표시 전용)<br>"
            "버스 형상은 탐색 시간·요금·추천 순위에 미반영"
        )
        if fallback_bus_segments:
            bus_accuracy_note += f"<br>도로 형상 미확인 버스 {fallback_bus_segments}개 구간은 정류소만 표시"
    else:
        bus_accuracy_note = "버스는 공식 노선 형상이 있는 구간에 경로선을 표시합니다."
    if has_routed_edges:
        road_accuracy_note = (
            "도보·따릉이·택시는 검증된 캐시 경로만 탐색"
            if routing_model.get("strictRoadCoverage") else
            "검증된 도로 캐시 구간은 실제 도로 형상·탐색 계산 반영"
        )
    else:
        road_accuracy_note = "경로를 확인한 구간에 도로 경로선을 표시합니다."
    route_accuracy_note = road_accuracy_note + "<br>" + bus_accuracy_note
    if display_only:
        route_accuracy_note += "<br>지도에 추가한 도로선은 표시용이며 기존 시간과 요금은 추정치입니다."
    route_attribution = (
        '<br>경로: <a href="https://routing.openstreetmap.de/about.html" target="_blank">FOSSGIS OSRM</a> · '
        '<a href="https://www.openstreetmap.org/copyright" target="_blank">© OpenStreetMap contributors</a> · '
        '<a href="https://www.openstreetmap.org/fixthemap" target="_blank">지도 오류 수정</a>'
        if has_routed_edges or display_only else ""
    )
    if official_bus_segments:
        route_attribution += (
            '<br>버스 경로: <a href="https://data.seoul.go.kr/dataList/OA-1095/L/1/datasetView.do" '
            'target="_blank">서울시 버스 노선 정보 조회</a>'
        )
    used_modes = {step["mode"] for path in paths for step in path.get("steps", [])}
    mode_legend = " · ".join(f'<span style="color:{color}">━━</span> {mode}'
                             for mode, color in MODE_COLORS.items() if mode in used_modes)
    legend_html = f"""
    <details style="position:fixed;bottom:32px;left:8px;max-width:min(330px,80vw);
                background:white;padding:9px 12px;border-radius:8px;
                border:1px solid #a4b4c3;font-size:12px;z-index:999;">
        <summary style="cursor:pointer;font-weight:700">지도와 경로 안내</summary>
        <p>{mode_legend}</p>
        <p>{route_accuracy_note}{route_attribution}</p>
        <p>{path_style_legend}</p>
    </details>
    """
    if data.get("timeModel"):
        departure=html.escape(str(query.get("departureTime","")))
        arrivals = " · ".join(html.escape(f'{path["label"]} {path["arrivalTime"]}') for path in paths)
        legend_html=legend_html.replace("</details>",
            f"<p>가상 운행표 출발 {departure} · 총 시간에 대기 포함 · 실제 버스 시간표 아님<br>도착 {arrivals}</p></details>")
    m.get_root().html.add_child(folium.Element(legend_html))

# =====================
# 2. Pareto 산점도
# =====================
def draw_chart(data, output_path="output/pareto.png"):
    paths = display_paths(data)
    if not paths:
        print("⚠️  차트에 표시할 경로가 없습니다.")
        return False

    fig, ax = plt.subplots(figsize=(9, 6))

    for i, path in enumerate(paths):
        color  = PATH_COLORS[i % len(PATH_COLORS)]
        marker = {"dijkstra": "o", "astar": "s", "pareto": "D"}.get(path["algo"], "o")
        ax.scatter(path["totalTime"], path["totalCost"], s=220, color=color, marker=marker, zorder=5)
        ax.annotate(path["label"],
                    xy=(path["totalTime"], path["totalCost"]),
                    xytext=(8, 8), textcoords="offset points",
                    fontsize=10, color=color)

    if data.get("paretoPaths"):
        sorted_paths = sorted(paths, key=lambda x: x["totalTime"])
        ax.plot([p["totalTime"] for p in sorted_paths],
                [p["totalCost"] for p in sorted_paths],
                "k--", alpha=0.25, linewidth=1)

    from matplotlib.lines import Line2D
    marker_map = {"dijkstra": "o", "astar": "s", "pareto": "D"}
    legend_elements = [Line2D([0], [0], marker=marker_map.get(algo, "o"), color="gray",
        linestyle="None", markersize=9, label="Pareto 후보" if algo == "pareto" else algo)
        for algo in dict.fromkeys(path["algo"] for path in paths)]
    ax.legend(handles=legend_elements, fontsize=10)
    ax.set_xlabel("소요 시간 (분)", fontsize=12)
    ax.set_ylabel("비용 (원)", fontsize=12)
    query = data.get("query", {})
    start_name = query.get("startName", query.get("start", "출발지"))
    end_name = query.get("endName", query.get("end", "도착지"))
    analysis_name = "Pareto 추천 후보" if data.get("paretoPaths") else "알고리즘 결과 비교"
    if data.get("paretoSearch", {}).get("complete") is False:
        analysis_name += " (탐색 한도 도달: 일부 후보)"
    ax.set_title(
        f"NightWay — 비용 vs 시간 {analysis_name}\n{start_name} → {end_name}",
        fontsize=13,
    )
    ax.yaxis.set_major_formatter(plt.FuncFormatter(lambda x, _: f"{int(x):,}원"))
    ax.grid(True, alpha=0.3)
    plt.tight_layout()
    output_path = Path(output_path)
    output_path.parent.mkdir(parents=True, exist_ok=True)
    fig.savefig(output_path, dpi=150)
    print(f"✅ 그래프 저장: {output_path}")
    if os.environ.get("NIGHTWAY_SHOW_PLOT") == "1":
        plt.show()
    else:
        plt.close(fig)
    return True


def main():
    parser = argparse.ArgumentParser(description="NightWay 경로 지도와 Pareto 차트 생성")
    parser.add_argument("--input", default="output/results.json", help="경로 결과 JSON")
    parser.add_argument("--map-output", default="output/map.html", help="지도 HTML 출력 경로")
    parser.add_argument("--chart-output", default="output/pareto.png", help="차트 PNG 출력 경로")
    parser.add_argument("--map-style", choices=("schematic", "online", "kakao"), default="schematic", help="오프라인 경로도 또는 온라인 지도 형식")
    args = parser.parse_args()

    print("=== NightWay 시각화 ===\n")
    data = load_results(args.input)
    if data is None:
        return 1
    if not data["paths"]:
        print("⚠️  시각화할 경로가 없습니다.")
        return 0

    map_created = draw_map(data, args.map_output, args.map_style)
    chart_created = draw_chart(data, args.chart_output)
    if not map_created or not chart_created:
        return 1

    print("\n✅ 완료! 출력 파일을 확인하세요.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
