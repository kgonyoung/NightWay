"""Read-only field verification for N13 and N51 route service metadata."""
from __future__ import annotations

import argparse
import json
import math
import os
import re
from datetime import datetime, timezone
from pathlib import Path

from bus_route_service import (
    RouteServiceApiError,
    fetch_route_service,
    route_service_api_status,
)
from data_validation import validate_bus
from secret_redaction import redact_credentials


ROOT = Path(__file__).resolve().parents[1]
DEFAULT_BUS_PATH = ROOT / "data" / "nightbus_official.json"
DEFAULT_ROUTES = ("N13", "N51")
TIME_PATTERN = re.compile(r"^(?:[01][0-9]|2[0-3]):[0-5][0-9]$")


def resolve_route(bus_data: dict, route_name: str) -> dict:
    matches = [route for route in bus_data["routes"] if route["name"] == route_name]
    if len(matches) != 1:
        raise ValueError(f"공식 스냅샷에서 노선을 하나로 해석하지 못했습니다: {route_name}")
    route = matches[0]
    return {"routeName": route_name, "routeId": route["officialRouteId"]}


def validate_observation(data: object, target: dict) -> dict:
    if not isinstance(data, dict) or data.get("model") != "seoul-bus-route-service-v1":
        raise ValueError("노선 운행정보 정규화 모델이 바뀌었습니다.")
    if data.get("routeId") != target["routeId"] or data.get("routeName") != target["routeName"]:
        raise ValueError("노선 운행정보가 요청 대상과 다릅니다.")
    if (data.get("advisoryOnly") is not True
            or data.get("directionSpecific") is not False
            or data.get("exactDepartures") is not False
            or data.get("dayTypeKnown") is not False
            or data.get("holidayKnown") is not False
            or data.get("usedForRouting") is not False):
        raise ValueError("노선 운행정보의 참고 전용 범위가 바뀌었습니다.")
    for field in ("startTerminal", "endTerminal"):
        if not isinstance(data.get(field), str) or not data[field].strip():
            raise ValueError(f"노선 운행정보의 {field} 값이 올바르지 않습니다.")
    for field in ("firstDeparture", "lastDeparture"):
        if not isinstance(data.get(field), str) or not TIME_PATTERN.fullmatch(data[field]):
            raise ValueError(f"노선 운행정보의 {field} 값이 올바르지 않습니다.")
    for field, maximum in (("headwayMinutes", 180), ("serviceWindowMinutes", 1440)):
        value = data.get(field)
        if type(value) is not int or not 1 <= value <= maximum:
            raise ValueError(f"노선 운행정보의 {field} 값이 올바르지 않습니다.")
    if data.get("lastBusOperating") is not None and type(data["lastBusOperating"]) is not bool:
        raise ValueError("노선 운행정보의 lastBusOperating 값이 올바르지 않습니다.")
    return data


def build_report(bus_data: dict, route_names: list[str], fetcher=fetch_route_service,
                 checked_at: datetime | None = None) -> dict:
    current = checked_at or datetime.now(timezone.utc)
    if current.utcoffset() is None:
        raise ValueError("검증 시각에는 시간대가 필요합니다.")
    targets = []
    for route_name in route_names:
        try:
            target = resolve_route(bus_data, route_name)
            data = validate_observation(fetcher(target["routeId"]), target)
            targets.append({
                "state": "ready",
                "routeName": route_name,
                "routeId": target["routeId"],
                "startTerminal": data.get("startTerminal"),
                "endTerminal": data.get("endTerminal"),
                "firstDeparture": data.get("firstDeparture"),
                "lastDeparture": data.get("lastDeparture"),
                "headwayMinutes": data.get("headwayMinutes"),
                "serviceWindowMinutes": data.get("serviceWindowMinutes"),
                "lastBusOperating": data.get("lastBusOperating"),
                "dayTypeKnown": False,
                "holidayKnown": False,
            })
        except (RouteServiceApiError, ValueError) as error:
            targets.append({
                "state": "error",
                "routeName": route_name,
                "error": redact_credentials(error, os.environ.get("SEOUL_BUS_API_KEY")),
            })
        except Exception:
            targets.append({
                "state": "error",
                "routeName": route_name,
                "error": "예상하지 못한 검증 오류가 발생했습니다.",
            })
    return {
        "schemaVersion": 1,
        "checkedAt": current.astimezone(timezone.utc).isoformat(timespec="seconds"),
        "sourceDate": bus_data.get("sourceDate"),
        "ok": bool(targets) and all(item["state"] == "ready" for item in targets),
        "advisoryOnly": True,
        "usedForRouting": False,
        "targets": targets,
    }


def configuration_report(state: str) -> dict:
    message = (
        "SEOUL_BUS_API_KEY가 설정되지 않았습니다."
        if state == "key-missing"
        else "HTTP API 사용 전 NIGHTWAY_ALLOW_INSECURE_BUS_API=1 확인이 필요합니다."
    )
    return {
        "schemaVersion": 1,
        "checkedAt": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "ok": False,
        "apiState": state,
        "error": message,
        "targets": [],
    }


def render_text(report: dict) -> str:
    lines = [f"노선 당일 운행정보 검증: {'READY' if report.get('ok') else 'INCOMPLETE'}"]
    if report.get("error"):
        lines.append(f"ERROR: {report['error']}")
    for target in report.get("targets", []):
        if target.get("state") == "ready":
            lines.append(
                f"- {target['routeName']}: {target['firstDeparture']}~{target['lastDeparture']} · "
                f"배차 {target['headwayMinutes']}분 · 방향/요일/공휴일 미확인"
            )
        else:
            lines.append(f"- {target.get('routeName')}: ERROR {target.get('error')}")
    return "\n".join(lines)


def main() -> int:
    parser = argparse.ArgumentParser(description="N13·N51 노선별 당일 첫차·막차 참고정보 검증")
    parser.add_argument("--bus-data", type=Path, default=DEFAULT_BUS_PATH)
    parser.add_argument("--route", action="append", dest="routes")
    parser.add_argument("--timeout", type=float, default=8.0)
    parser.add_argument("--json", action="store_true")
    args = parser.parse_args()
    if not math.isfinite(args.timeout) or args.timeout <= 0:
        parser.error("--timeout은 0보다 큰 유한한 숫자여야 합니다.")
    routes = args.routes or list(DEFAULT_ROUTES)
    if len(routes) != len(set(routes)):
        parser.error("같은 노선을 중복 지정할 수 없습니다.")
    status = route_service_api_status()
    if status["state"] != "ready":
        report = configuration_report(status["state"])
    else:
        try:
            bus_data = validate_bus(json.loads(args.bus_data.read_text(encoding="utf-8")))

            def fetcher(route_id: str) -> dict:
                return fetch_route_service(route_id, timeout=args.timeout)

            report = build_report(bus_data, routes, fetcher=fetcher)
        except (OSError, json.JSONDecodeError, KeyError, TypeError, ValueError) as error:
            report = configuration_report("local-data-error")
            report["error"] = f"공식 버스 스냅샷을 검증하지 못했습니다: {error}"
    print(json.dumps(report, ensure_ascii=False, indent=2) if args.json else render_text(report))
    return 0 if report.get("ok") else 1


if __name__ == "__main__":
    raise SystemExit(main())
