"""Standalone offline SVG route diagram: no tiles, CDN or routing requests.

Coordinates preserve geographic direction but lines are schematic, not roads.
Each candidate has its own diagram and full, accessible step list.
"""
from __future__ import annotations
import html
import math
from pathlib import Path

COLORS = {"도보":"#218456", "버스":"#2266b3", "택시":"#cc5027", "따릉이":"#8646b2"}


def coordinate(lat, lng):
    if (isinstance(lat, bool) or isinstance(lng, bool) or not isinstance(lat, (int,float))
            or not isinstance(lng, (int,float)) or not -90 <= lat <= 90 or not -180 <= lng <= 180
            or not math.isfinite(lat) or not math.isfinite(lng)):
        raise ValueError("지도 좌표가 올바르지 않습니다.")
    return lat, lng


def mode_label(step):
    text = str(step["mode"])
    if step.get("bikeAction"):
        text += " " + str(step["bikeAction"])
    route = str(step.get("routeId", ""))
    if route:
        text += " · " + ("시연 연결" if route.startswith("DEMO_") else route)
    if step["mode"] == "버스" and isinstance(step.get("busBoarding"), bool):
        text += " · " + ("새 탑승" if step["busBoarding"] else "계속 탑승")
    return html.escape(text)


def draw_schematic_map(data, output_path):
    paths = data.get("paretoPaths") or data.get("paths", [])
    if not paths:
        return False
    nodes = {}
    for path in paths:
        for step in path.get("steps", []):
            for prefix in ("from", "to"):
                point = coordinate(step[f"{prefix}Lat"], step[f"{prefix}Lng"])
                nodes[step[prefix]] = {"name":step[f"{prefix}Name"], "point":point}
    query = data.get("query", {})
    for prefix in ("start", "end"):
        if query.get(prefix) and f"{prefix}Lat" in query and f"{prefix}Lng" in query:
            nodes[query[prefix]] = {"name":query.get(f"{prefix}Name", query[prefix]),
                                   "point":coordinate(query[f"{prefix}Lat"], query[f"{prefix}Lng"])}
    if not nodes:
        return False
    indexed = {id:index+1 for index,id in enumerate(nodes)}
    points = [node["point"] for node in nodes.values()]
    center_lat = sum(point[0] for point in points)/len(points)
    # Common extent across candidates prevents an apparent distance change when switching.
    projected = {id:(node["point"][1]*math.cos(math.radians(center_lat)), -node["point"][0]) for id,node in nodes.items()}
    xs = [p[0] for p in projected.values()]; ys = [p[1] for p in projected.values()]
    cx=(min(xs)+max(xs))/2; cy=(min(ys)+max(ys))/2
    scale = min(840/max(max(xs)-min(xs), .002), 330/max(max(ys)-min(ys), .002))
    positions = {id:(480+(point[0]-cx)*scale, 220+(point[1]-cy)*scale) for id,point in projected.items()}
    buttons=[]; groups=[]; details=[]
    for index,path in enumerate(paths):
        label=html.escape(str(path["label"]))
        cost=int(path.get("totalCost", sum(step["cost"] for step in path.get("steps",[]))))
        time=int(path.get("totalTime", sum(step["time"] for step in path.get("steps",[]))))
        buttons.append(f'<button type="button" data-route="{index}" aria-pressed="{str(index==0).lower()}">{label} · {cost:,}원 · {time}분</button>')
        elements=[]; rows=[]; used=set()
        for number,step in enumerate(path.get("steps", []), 1):
            a,b=step["from"],step["to"]; used.update((a,b))
            x1,y1=positions[a]; x2,y2=positions[b]
            color=COLORS.get(step["mode"],"#777")
            text=f'{mode_label(step)} · {step["cost"]:,}원 · {step["time"]}분'
            timing_text=(f' (이동 {step["travelTime"]} + 대기 {step["waitTime"]}분)'
                         if data.get("timeModel") else "")
            text+=timing_text
            if a != b:
                dash=' stroke-dasharray="7 5"' if step["mode"] == "도보" else ""
                elements.append(f'<line x1="{x1:.2f}" y1="{y1:.2f}" x2="{x2:.2f}" y2="{y2:.2f}" stroke="{color}" stroke-width="4"{dash}><title>{text}</title></line>')
                mx=(x1+x2)/2; my=(y1+y2)/2
                # Short local segments use their title and step list, not overlapping labels.
                if math.hypot(x2-x1, y2-y1) >= 80:
                    elements.append(f'<text x="{mx:.2f}" y="{my-8:.2f}" class="segment">{mode_label(step)}</text>')
            location = f'{html.escape(str(step["fromName"]))} → {html.escape(str(step["toName"]))}'
            if step.get("bikeAction") in ("대여","반납"):
                location = f'{html.escape(str(step["fromName"]))}에서 {html.escape(str(step["bikeAction"]))}'
            rows.append(f'<li><strong>{number}. {mode_label(step)}</strong><span>{location}</span><small>{step["cost"]:,}원 · {step["time"]}분{timing_text}</small></li>')
        if not used:
            used = set(nodes)
            rows.append('<li>출발지와 도착지가 같습니다. 이동·대여·요금 없음.</li>')
        number_boxes=[]
        for id in sorted(used, key=indexed.get):
            x,y=positions[id]; is_start=id==query.get("start"); is_end=id==query.get("end")
            color="#218456" if is_start else "#c53b38" if is_end else "#334155"
            title=html.escape(str(nodes[id]["name"]))
            nx,ny=x+12,y-12
            while any(abs(nx-bx)<24 and abs(ny-by)<18 for bx,by in number_boxes):
                ny-=20
            number_boxes.append((nx,ny))
            elements.append(f'<circle cx="{x:.2f}" cy="{y:.2f}" r="9" fill="{color}" stroke="white" stroke-width="2"><title>{title}</title></circle><text x="{nx:.2f}" y="{ny:.2f}" class="node-number">{indexed[id]}</text>')
        hidden=' hidden' if index else ""
        groups.append(f'<g data-panel="{index}"{hidden}>{"".join(elements)}</g>')
        arrival=(f' · 대기 {path["totalWaitTime"]}분 · 도착 {html.escape(path["arrivalTime"])}'
                 if data.get("timeModel") else "")
        details.append(f'<section data-panel="{index}"{hidden}><h2>{label} · {cost:,}원 · {time}분{arrival}</h2><ol>{"".join(rows)}</ol></section>')
    catalog=''.join(f'<li><b>{indexed[id]}</b> {html.escape(str(node["name"]))}</li>' for id,node in nodes.items())
    used_modes = {step["mode"] for path in paths for step in path.get("steps", [])}
    legend=''.join(f'<span style="color:{color}">━ {mode}</span>'
                   for mode,color in COLORS.items() if mode in used_modes)
    title=f'{query.get("startName",query.get("start","출발지"))} → {query.get("endName",query.get("end","도착지"))}'
    markup = '''<!doctype html><html lang="ko"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<meta http-equiv="Content-Security-Policy" content="default-src 'none'; style-src 'unsafe-inline'; script-src 'unsafe-inline'">
<title>NightWay 오프라인 경로도</title><style>
*{box-sizing:border-box}body{margin:0;background:#f4f7fb;color:#172536;font:15px system-ui,'Malgun Gothic',sans-serif}main{max-width:1100px;margin:auto;padding:20px}h1{font-size:24px;margin:0 0 8px}h2{font-size:18px}.notice{padding:12px;border-left:4px solid #c78b24;background:#fff4da;line-height:1.6}.routes{display:flex;gap:8px;flex-wrap:wrap;margin:16px 0}button{padding:10px 14px;border:1px solid #a9b9cc;border-radius:8px;background:white;font:inherit;cursor:pointer}button[aria-pressed=true]{background:#225d92;color:white}svg{display:block;width:100%;background:white;border:1px solid #d2dce8;border-radius:12px}[hidden]{display:none!important}.segment{font-size:13px;fill:#34435b;paint-order:stroke;stroke:white;stroke-width:5px;stroke-linejoin:round}.node-number{font-size:14px;font-weight:700;fill:#172536;paint-order:stroke;stroke:white;stroke-width:4px}.legend{display:flex;gap:20px;flex-wrap:wrap;margin:12px 0}.catalog{display:flex;gap:12px 22px;flex-wrap:wrap;list-style:none;padding:0}.catalog b{padding:2px 6px;background:#e0e9f3;border-radius:4px}section{background:white;border:1px solid #d2dce8;border-radius:12px;padding:16px;margin-top:16px}ol{padding:0;list-style:none}ol li{display:grid;grid-template-columns:190px 1fr 140px;gap:8px;border-top:1px solid #e2e8f0;padding:12px 0;line-height:1.5}small{font-size:13px;color:#526479}footer{font-size:13px;color:#526479;margin:18px 0}@media(max-width:650px){main{padding:12px}ol li{grid-template-columns:1fr}h1{font-size:20px}.segment{font-size:15px}}
</style></head><body><main><h1>NightWay 오프라인 경로도</h1>'''
    markup += f'<p>{html.escape(str(title))}</p><p class="notice">정류소와 도착점 좌표를 직선으로 연결한 위치 개략도입니다. 위쪽이 북쪽입니다.</p>'
    if data.get("timeModel"):
        departure=html.escape(str(query.get("departureTime","")))
        markup+=f'<p class="notice">가상 운행표 출발 {departure} · 실제 버스 시간표 아님. 총 시간에 새 탑승 전 대기 포함, 계속 탑승은 대기 0분. +1일은 운행일 기점 날짜의 다음날입니다. 날짜·요일·공휴일·다음 운행일은 반영하지 않습니다.</p>'
    markup += f'<nav class="routes" aria-label="추천 경로 선택">{"".join(buttons)}</nav><svg viewBox="0 0 960 440" role="img" aria-label="선택한 경로의 좌표 연결도"><text x="925" y="32" class="node-number">↑ N</text>{"".join(groups)}</svg><div class="legend">{legend}</div><ul class="catalog">{catalog}</ul>{"".join(details)}'
    markup += '<footer>요금·시간은 탐색 모델의 추정 결과입니다.'
    if "따릉이" in used_modes:
        markup += ' 대여·반납 가능 여부는 이용 직전에 확인하세요.'
    markup += '''</footer></main><script>
const buttons = [...document.querySelectorAll('[data-route]')];
const panels = document.querySelectorAll('[data-panel]');
function showCandidate(button) {
  buttons.forEach(item => item.setAttribute('aria-pressed', String(item === button)));
  panels.forEach(panel => panel.toggleAttribute('hidden', panel.dataset.panel !== button.dataset.route));
}
buttons.forEach(button => button.addEventListener('click', () => showCandidate(button)));
if (typeof location !== 'undefined') {
  const candidate = new URLSearchParams(location.search).get('candidate');
  const initial = buttons.find(button => button.dataset.route === candidate);
  if (initial) showCandidate(initial);
}
if (typeof window !== 'undefined' && window.parent !== window) {
  document.querySelector('.routes').hidden = true;
  window.addEventListener('message', event => {
    if (event.origin !== location.origin || event.source !== window.parent || event.data?.type !== 'nightway:candidate') return;
    const button = buttons[event.data.index];
    if (Number.isInteger(event.data.index) && button) showCandidate(button);
  });
}
</script></body></html>'''
    output=Path(output_path); output.parent.mkdir(parents=True,exist_ok=True)
    output.write_text(markup,encoding="utf-8")
    print(f"✅ 오프라인 경로도 저장: {output}")
    return True
