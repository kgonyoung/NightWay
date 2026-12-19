"""Render a Kakao map document. The web server inserts the SDK URL on delivery."""

from jinja2 import Environment


SDK_PLACEHOLDER = 'data-sdk="__NIGHTWAY_KAKAO_SDK_URL__"'


def render_kakao_map(endpoints=(), candidates=()):
    return MAP_TEMPLATE.render(endpoints=endpoints, candidates=candidates)


MAP_TEMPLATE = Environment(autoescape=True).from_string("""<!doctype html>
<html lang="ko">
<head>
  <meta charset="utf-8">
  <meta name="viewport" content="width=device-width,initial-scale=1">
  <title>NightWay 카카오맵</title>
  <style>
    html, body, #map { width: 100%; height: 100%; margin: 0; }
    #map { background: #edf2f7; }
    .map-note, .map-pin, .map-detail { font: 600 13px/1.45 system-ui, sans-serif; }
    .map-note { position: absolute; z-index: 10; left: 12px; bottom: 28px;
      max-width: calc(100% - 68px); border-radius: 8px; padding: 6px 10px;
      color: #23354b; background: #fff; box-shadow: 0 1px 6px #172d4a30; }
    .map-note[hidden] { display: none; }
    .map-pin { border-radius: 20px; background: #1656ad; color: white; padding: 5px 10px; }
    .map-pin.end { background: #b52f47; }
    .map-detail { padding: 8px; color: #23354b; max-width: 240px; }
  </style>
</head>
<body data-sdk="__NIGHTWAY_KAKAO_SDK_URL__">
  <div id="map" aria-label="NightWay 카카오맵"></div>
  <div id="map-note" class="map-note" role="status">카카오맵을 불러오는 중입니다.</div>
  <script>
    const endpoints = {{ endpoints | tojson }};
    const candidates = {{ candidates | tojson }};
    const note = document.getElementById('map-note');
    const selected = new URLSearchParams(window.location.search).get('candidate');
    let active = /^[0-9]+$/.test(selected || '') && candidates[Number(selected)] ? Number(selected) : 0;
    let pendingFocus = null;
    let displayCandidate;
    let focusLeg;
    let failed = false;
    const timeout = setTimeout(unavailable, 8500);

    function unavailable() {
      if (failed) return;
      failed = true;
      clearTimeout(timeout);
      note.hidden = false;
      note.textContent = '카카오맵을 불러오지 못했습니다. 키와 사용 도메인을 확인하세요.';
      if (window.parent !== window) window.parent.postMessage('nightway:kakao-unavailable', location.origin);
    }

    window.addEventListener('message', event => {
      if (event.origin !== location.origin || event.source !== window.parent) return;
      const message = event.data;
      if (!message || !Number.isInteger(message.index) || !candidates[message.index]) return;
      if (message.type === 'nightway:candidate' && message.index !== active) {
        active = message.index;
        pendingFocus = null;
        displayCandidate?.();
      }
      if (message.type === 'nightway:focus-leg' && message.index === active) {
        pendingFocus = message;
        focusLeg?.(message);
      }
    });

    function initMap() {
      if (failed) return;
      const maps = window.kakao.maps;
      const latLng = point => new maps.LatLng(...point);
      const map = new maps.Map(document.getElementById('map'), {center: latLng(endpoints[0]?.point || [37.562, 126.988]), level: 8});
      map.addControl(new maps.MapTypeControl(), maps.ControlPosition.TOPRIGHT);
      map.addControl(new maps.ZoomControl(), maps.ControlPosition.RIGHT);
      const info = new maps.InfoWindow({removable: true});
      let overlays = [];

      function showDetail(position, text) {
        const label = document.createElement('div');
        label.className = 'map-detail';
        label.textContent = text;
        info.setPosition(position);
        info.setContent(label);
        info.open(map);
      }

      function fit(points) {
        if (!points.length) return;
        if (points.every(point => point[0] === points[0][0] && point[1] === points[0][1])) {
          map.setLevel(4);
          map.panTo(latLng(points[0]));
          return;
        }
        const bounds = new maps.LatLngBounds();
        for (const point of points) bounds.extend(latLng(point));
        map.setBounds(bounds, 56, 52, 56, 52);
      }

      function segmentPoints(steps) {
        return steps.flatMap(step => [step.from, ...(step.geometry || []), step.to]);
      }

      function drawLine(points, step, reference = false) {
        const path = points.map(latLng);
        const strokeStyle = reference ? 'shortdot' : (step.walk ? 'shortdash' : 'solid');
        const detail = reference ? `${step.detail} · 위치 연결 참고선` : step.detail;
        overlays.push(new maps.Polyline({map, path, strokeWeight: 10, strokeColor: '#ffffff',
          strokeOpacity: 0.95, strokeStyle: reference ? strokeStyle : 'solid'}));
        const line = new maps.Polyline({map, path, strokeWeight: 6, strokeColor: step.color,
          strokeOpacity: 1, strokeStyle});
        maps.event.addListener(line, 'click', event => showDetail(event.latLng, detail));
        overlays.push(line);
      }

      function drawReference(from, to, step) {
        if (from[0] === to[0] && from[1] === to[1]) return false;
        drawLine([from, to], step, true);
        return true;
      }

      for (const endpoint of endpoints) {
        const pin = document.createElement('button');
        pin.type = 'button';
        pin.className = `map-pin ${endpoint.kind}`;
        pin.textContent = endpoint.label;
        pin.title = endpoint.name;
        const position = latLng(endpoint.point);
        pin.addEventListener('click', () => showDetail(position, endpoint.name));
        new maps.CustomOverlay({map, position, content: pin, yAnchor: 1, zIndex: 3, clickable: true});
      }

      displayCandidate = () => {
        info.close();
        for (const layer of overlays) layer.setMap(null);
        overlays = [];
        const steps = candidates[active] || [];
        const dots = new Set();
        let hasReference = false;
        for (const step of steps) {
          if (!step.pointOnly && step.geometry) {
            drawLine(step.geometry, step);
            const joinsStart = drawReference(step.from, step.geometry[0], step);
            const joinsEnd = drawReference(step.geometry.at(-1), step.to, step);
            hasReference ||= joinsStart || joinsEnd;
          } else if (!step.pointOnly && drawReference(step.from, step.to, step)) {
            hasReference = true;
          }
          if (step.showStops) {
            for (const point of [step.from, step.to]) {
              const id = `${point}:${step.color}`;
              if (dots.has(id)) continue;
              dots.add(id);
              overlays.push(new maps.Circle({map, center: latLng(point), radius: 9, strokeWeight: 2,
                strokeColor: step.color, strokeOpacity: 1, fillColor: '#ffffff', fillOpacity: 1}));
            }
          }
        }
        note.hidden = !hasReference;
        note.textContent = hasReference ? '촘촘한 점선은 도로 형상이 없는 구간을 위치 기준으로 이은 참고선입니다.' : '';
        fit([...endpoints.map(endpoint => endpoint.point), ...segmentPoints(steps)]);
      };

      focusLeg = ({start, end}) => {
        const steps = candidates[active] || [];
        if (!Number.isInteger(start) || !Number.isInteger(end) || start < 0 || end <= start || end > steps.length) return;
        info.close();
        fit(segmentPoints(steps.slice(start, end)));
      };
      displayCandidate();
      if (pendingFocus) focusLeg(pendingFocus);
      clearTimeout(timeout);
    }

    const sdk = document.createElement('script');
    sdk.src = document.body.dataset.sdk;
    sdk.referrerPolicy = 'origin';
    sdk.onerror = unavailable;
    sdk.onload = () => {
      if (failed) return;
      const maps = window.kakao?.maps;
      if (!maps?.load) { unavailable(); return; }
      maps.load(() => {
        try { initMap(); } catch (_) { unavailable(); }
      });
    };
    document.head.appendChild(sdk);
  </script>
</body>
</html>
""")
