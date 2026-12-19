"""Read-only NightWay deployment preflight.

Core routing readiness fails the command. Optional live/shape integrations are
warnings unless explicitly required by a deployment.
"""
from __future__ import annotations

import argparse
import json
from datetime import datetime, timezone

from manage_route_artifacts import audit_routes
from web_app import DATA_DIR, ROUTES_DIR, data_status


def build_report(status: dict, *, require_route_shapes: bool = False,
                 require_live_arrivals: bool = False,
                 artifact_summary: dict | None = None,
                 require_artifacts_clean: bool = False) -> dict:
    bus = status.get("bus") if isinstance(status, dict) else None
    backend = status.get("backend") if isinstance(status, dict) else None
    bus = bus if isinstance(bus, dict) else {}
    backend = backend if isinstance(backend, dict) else {}
    route_shapes = bus.get("routeShapes") if isinstance(bus.get("routeShapes"), dict) else {"state": "missing"}
    live_arrivals = bus.get("liveArrivals") if isinstance(bus.get("liveArrivals"), dict) else {"state": "key-missing"}
    service_windows = bus.get("serviceWindows") if isinstance(bus.get("serviceWindows"), dict) else {"state": "missing"}

    failures: list[str] = []
    warnings: list[str] = []
    if backend.get("state") != "ready":
        failures.append("탐색 엔진을 실행할 수 없습니다.")
    routes = bus.get("routes")
    stops = bus.get("stops")
    if type(routes) is not int or routes <= 0 or type(stops) is not int or stops <= 0:
        failures.append("공식 버스 노선 또는 정류소 스냅샷이 비어 있습니다.")
    if service_windows.get("state") != "ready":
        warnings.append("공식 운행시간 참고자료가 준비되지 않았습니다.")
    if route_shapes.get("state") != "ready":
        message = "공식 버스 노선 형상 캐시가 준비되지 않았습니다."
        (failures if require_route_shapes else warnings).append(message)
    if live_arrivals.get("state") != "ready":
        message = "실시간 도착정보 조회가 준비되지 않았습니다."
        (failures if require_live_arrivals else warnings).append(message)

    artifacts = artifact_summary if isinstance(artifact_summary, dict) else {"state": "not-checked"}
    if artifacts.get("state") == "unavailable":
        warnings.append("저장 결과 보존 상태를 점검하지 못했습니다.")
    elif artifacts.get("state") != "not-checked":
        issue_count = sum(
            value for key in ("invalid", "missing", "unsafe", "pending", "ignored")
            if type(value := artifacts.get(key)) is int
        )
        artifacts = {
            key: artifacts.get(key, 0)
            for key in ("total", "valid", "invalid", "missing", "protected", "unsafe",
                        "withIssues", "ignored", "pending", "totalBytes")
        }
        artifacts["state"] = "ready" if issue_count == 0 else "attention"
        if issue_count:
            message = (
                "저장 결과 감사에 확인할 항목이 있습니다: "
                f"손상 {artifacts['invalid']}개, 미완료 {artifacts['missing']}개, "
                f"안전하지 않음 {artifacts['unsafe']}개, 임시 {artifacts['pending']}개, "
                f"무시 {artifacts['ignored']}개."
            )
            (failures if require_artifacts_clean else warnings).append(message)

    return {
        "schemaVersion": 1,
        "checkedAt": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "ok": not failures,
        "core": {
            "backend": backend,
            "bus": {
                "model": bus.get("model"),
                "routes": routes,
                "stops": stops,
                "sourceDate": bus.get("sourceDate"),
                "sourceAgeDays": bus.get("sourceAgeDays"),
            },
        },
        "optional": {
            "serviceWindows": service_windows,
            "routeShapes": route_shapes,
            "liveArrivals": live_arrivals,
            "routeArtifacts": artifacts,
        },
        "failures": failures,
        "warnings": warnings,
    }


def render_text(report: dict) -> str:
    core = report["core"]
    bus = core["bus"]
    backend = core["backend"]
    routes = bus.get("routes")
    stops = bus.get("stops")
    routes_text = f"{routes:,}개 노선" if type(routes) is int else "노선 수 확인 불가"
    stops_text = f"{stops:,}개 정류소 순서" if type(stops) is int else "정류소 순서 수 확인 불가"
    lines = [
        f"NightWay preflight: {'READY' if report['ok'] else 'FAILED'}",
        f"- 탐색 엔진: {backend.get('state', 'unknown')} ({backend.get('kind', 'unknown')})",
        f"- 공식 버스: {routes_text}, {stops_text}",
        f"- 자료 기준일: {bus.get('sourceDate') or '미기록'}"
        + (f" ({bus['sourceAgeDays']}일 경과)" if type(bus.get("sourceAgeDays")) is int else ""),
        f"- 운행시간 참고: {report['optional']['serviceWindows'].get('state', 'unknown')}",
        f"- 버스 노선 형상: {report['optional']['routeShapes'].get('state', 'unknown')}",
        f"- 실시간 도착정보: {report['optional']['liveArrivals'].get('state', 'unknown')}",
        f"- 저장 결과: {report['optional']['routeArtifacts'].get('state', 'unknown')}"
        + (f" · 정상 {report['optional']['routeArtifacts'].get('valid', 0):,}/"
           f"전체 {report['optional']['routeArtifacts'].get('total', 0):,}"
           if report['optional']['routeArtifacts'].get('state') in {"ready", "attention"} else ""),
    ]
    lines.extend(f"ERROR: {message}" for message in report["failures"])
    lines.extend(f"WARN: {message}" for message in report["warnings"])
    return "\n".join(lines)


def main() -> int:
    parser = argparse.ArgumentParser(description="NightWay 핵심·선택 기능 배포 전 읽기 전용 진단")
    parser.add_argument("--json", action="store_true", help="기계 판독용 JSON 출력")
    parser.add_argument("--require-route-shapes", action="store_true", help="공식 버스 노선 형상 캐시를 필수로 검사")
    parser.add_argument("--require-live-arrivals", action="store_true", help="실시간 도착정보 API 준비를 필수로 검사")
    parser.add_argument("--require-artifacts-clean", action="store_true", help="저장 결과 감사의 모든 확인 항목을 실패로 처리")
    args = parser.parse_args()
    try:
        status = data_status()
        try:
            artifact_summary = audit_routes(
                ROUTES_DIR, DATA_DIR / "protected_routes.json"
            )["summary"]
        except (OSError, json.JSONDecodeError, KeyError, TypeError, ValueError):
            artifact_summary = {"state": "unavailable"}
        report = build_report(
            status,
            require_route_shapes=args.require_route_shapes,
            require_live_arrivals=args.require_live_arrivals,
            artifact_summary=artifact_summary,
            require_artifacts_clean=args.require_artifacts_clean,
        )
    except (OSError, json.JSONDecodeError, KeyError, TypeError, ValueError) as error:
        report = {
            "schemaVersion": 1,
            "checkedAt": datetime.now(timezone.utc).isoformat(timespec="seconds"),
            "ok": False,
            "core": {"backend": {}, "bus": {}},
            "optional": {"serviceWindows": {}, "routeShapes": {}, "liveArrivals": {}, "routeArtifacts": {}},
            "failures": [f"상태 자료를 검증하지 못했습니다: {error}"],
            "warnings": [],
        }
    print(json.dumps(report, ensure_ascii=False, indent=2) if args.json else render_text(report))
    return 0 if report["ok"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
