"""Safely verify representative Seoul live-arrival responses.

The command performs read-only provider calls for N13 and N51 by default.  Its
report intentionally omits the API key, provider XML, message text, vehicle
IDs, and plate numbers while retaining enough field-presence information to
detect schema drift.
"""
from __future__ import annotations

import argparse
import json
import math
import os
from datetime import datetime, timezone
from pathlib import Path

from bus_arrival import ArrivalApiError, arrival_api_status, fetch_arrivals
from data_validation import validate_bus
from secret_redaction import redact_credentials


ROOT = Path(__file__).resolve().parents[1]
DEFAULT_BUS_PATH = ROOT / "data" / "nightbus_official.json"
DEFAULT_ROUTES = ("N13", "N51")
REPRESENTATIVE_STOP_IDS = {
    "N13": "121000011",  # 지하철2호선강남역
    "N51": "113000422",  # 홍대입구역
}
ARRIVAL_FIELDS = (
    "message", "estimatedSeconds", "remainingStops", "vehicleId",
    "vehicleNumber", "lastBus", "arrived",
)


def resolve_target(bus_data: dict, route_name: str,
                   representative_stop_ids: dict[str, str] | None = None) -> dict:
    stop_ids = REPRESENTATIVE_STOP_IDS if representative_stop_ids is None else representative_stop_ids
    stop_id = stop_ids.get(route_name)
    if stop_id is None:
        raise ValueError(f"대표 정류소가 지정되지 않은 노선입니다: {route_name}")
    routes = [route for route in bus_data["routes"] if route["name"] == route_name]
    if len(routes) != 1:
        raise ValueError(f"공식 스냅샷에서 노선을 하나로 해석하지 못했습니다: {route_name}")
    route = routes[0]
    stops = [stop for stop in route["stops"] if stop["officialStopId"] == stop_id]
    if len(stops) != 1:
        raise ValueError(f"공식 스냅샷에서 대표 정류소를 하나로 해석하지 못했습니다: {route_name}")
    stop = stops[0]
    return {
        "routeName": route_name,
        "routeId": route["officialRouteId"],
        "stopName": stop["name"],
        "stopId": stop["officialStopId"],
        "sequence": stop["sequence"],
    }


def _optional_nonnegative_int(value: object, label: str) -> int | None:
    if value is None:
        return None
    if type(value) is not int or value < 0:
        raise ValueError(f"{label} 필드 형식이 바뀌었습니다.")
    return value


def _optional_bool(value: object, label: str) -> bool | None:
    if value is not None and type(value) is not bool:
        raise ValueError(f"{label} 필드 형식이 바뀌었습니다.")
    return value


def redact_observation(payload: dict, target: dict) -> dict:
    if not isinstance(payload, dict) or payload.get("model") != "seoul-bus-arrival-v1":
        raise ValueError("도착정보 정규화 모델이 바뀌었습니다.")
    for key in ("stopId", "routeId", "sequence"):
        if payload.get(key) != target[key]:
            raise ValueError(f"도착정보의 {key}가 요청 대상과 다릅니다.")
    provider_route = payload.get("routeName")
    if provider_route is not None and provider_route != target["routeName"]:
        raise ValueError("제공기관 노선명이 요청 노선과 다릅니다.")
    provider_stop = payload.get("stopName")
    if provider_stop is not None and not isinstance(provider_stop, str):
        raise ValueError("제공기관 정류소명 형식이 바뀌었습니다.")
    provider_time = payload.get("providerTime")
    if provider_time is not None and not isinstance(provider_time, str):
        raise ValueError("제공기관 시각 형식이 바뀌었습니다.")
    arrivals = payload.get("arrivals")
    if not isinstance(arrivals, list):
        raise ValueError("도착예정 목록 형식이 바뀌었습니다.")

    redacted = []
    seen_orders = set()
    for index, arrival in enumerate(arrivals):
        if not isinstance(arrival, dict):
            raise ValueError("도착예정 항목 형식이 바뀌었습니다.")
        order = arrival.get("order")
        if type(order) is not int or order not in {1, 2} or order in seen_orders:
            raise ValueError("도착예정 차량 순번 형식이 바뀌었습니다.")
        seen_orders.add(order)
        for field in ("message", "vehicleId", "vehicleNumber"):
            if arrival.get(field) is not None and not isinstance(arrival[field], str):
                raise ValueError(f"{field} 필드 형식이 바뀌었습니다.")
        estimated = _optional_nonnegative_int(arrival.get("estimatedSeconds"), "estimatedSeconds")
        remaining = _optional_nonnegative_int(arrival.get("remainingStops"), "remainingStops")
        last_bus = _optional_bool(arrival.get("lastBus"), "lastBus")
        arrived = _optional_bool(arrival.get("arrived"), "arrived")
        present = [field for field in ARRIVAL_FIELDS if arrival.get(field) is not None]
        if not present:
            raise ValueError(f"도착예정 {index + 1}번 항목에 관측 가능한 필드가 없습니다.")
        redacted.append({
            "order": order,
            "presentFields": present,
            "estimatedSeconds": estimated,
            "remainingStops": remaining,
            "lastBus": last_bus,
            "arrived": arrived,
            "messagePresent": arrival.get("message") is not None,
            "vehicleIdPresent": arrival.get("vehicleId") is not None,
            "vehicleNumberPresent": arrival.get("vehicleNumber") is not None,
        })

    return {
        **target,
        "state": "ready" if redacted else "no-arrivals",
        "providerStopName": provider_stop,
        "providerTimePresent": provider_time is not None,
        "arrivalCount": len(redacted),
        "arrivals": redacted,
    }


def build_report(bus_data: dict, route_names: list[str], fetcher=fetch_arrivals,
                 representative_stop_ids: dict[str, str] | None = None,
                 checked_at: datetime | None = None) -> dict:
    current = checked_at or datetime.now(timezone.utc)
    if current.utcoffset() is None:
        raise ValueError("검증 시각에는 시간대가 필요합니다.")
    observations = []
    for route_name in route_names:
        try:
            target = resolve_target(bus_data, route_name, representative_stop_ids)
            payload = fetcher(target["stopId"], target["routeId"], target["sequence"])
            observations.append(redact_observation(payload, target))
        except (ArrivalApiError, ValueError) as error:
            observations.append({
                "routeName": route_name,
                "state": "error",
                "error": redact_credentials(error, os.environ.get("SEOUL_BUS_API_KEY")),
            })
        except Exception:
            observations.append({
                "routeName": route_name,
                "state": "error",
                "error": "예상하지 못한 검증 오류가 발생했습니다.",
            })
    return {
        "schemaVersion": 1,
        "checkedAt": current.astimezone(timezone.utc).isoformat(timespec="seconds"),
        "sourceDate": bus_data.get("sourceDate"),
        "ok": bool(observations) and all(item["state"] == "ready" for item in observations),
        "privacy": {
            "apiKeyIncluded": False,
            "rawProviderResponseIncluded": False,
            "messageTextIncluded": False,
            "vehicleIdentifiersIncluded": False,
        },
        "targets": observations,
    }


def configuration_report(state: str) -> dict:
    if state == "key-missing":
        message = "SEOUL_BUS_API_KEY가 설정되지 않았습니다."
    elif state == "insecure-blocked":
        message = "HTTP API 사용 전 NIGHTWAY_ALLOW_INSECURE_BUS_API=1 확인이 필요합니다."
    else:
        message = "실시간 도착정보 API 설정이 준비되지 않았습니다."
    return {
        "schemaVersion": 1,
        "checkedAt": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "ok": False,
        "apiState": state,
        "error": message,
        "targets": [],
    }


def render_text(report: dict) -> str:
    lines = [f"실시간 도착 현장 검증: {'READY' if report.get('ok') else 'INCOMPLETE'}"]
    if report.get("error"):
        lines.append(f"ERROR: {report['error']}")
    for target in report.get("targets", []):
        route = target.get("routeName", "unknown")
        state = target.get("state", "unknown")
        if state == "ready":
            lines.append(
                f"- {route}: {target.get('stopName')} · 도착예정 {target.get('arrivalCount', 0)}건 · "
                f"제공기관 시각 {'있음' if target.get('providerTimePresent') else '없음'}"
            )
        elif state == "no-arrivals":
            lines.append(f"- {route}: 현재 도착예정 차량이 없어 필드 검증을 완료하지 못했습니다.")
        else:
            lines.append(f"- {route}: ERROR {target.get('error', '검증 실패')}")
    return "\n".join(lines)


def main() -> int:
    parser = argparse.ArgumentParser(
        description="N13·N51 대표 정류소 실시간 도착정보의 안전한 현장 검증"
    )
    parser.add_argument("--bus-data", type=Path, default=DEFAULT_BUS_PATH)
    parser.add_argument("--route", action="append", dest="routes",
                        help="검증할 노선명; 생략하면 N13과 N51")
    parser.add_argument("--timeout", type=float, default=8.0)
    parser.add_argument("--json", action="store_true")
    args = parser.parse_args()

    if not math.isfinite(args.timeout) or args.timeout <= 0:
        parser.error("--timeout은 0보다 큰 유한한 숫자여야 합니다.")
    routes = args.routes or list(DEFAULT_ROUTES)
    if len(routes) != len(set(routes)):
        parser.error("같은 노선을 중복 지정할 수 없습니다.")
    status = arrival_api_status()
    if status["state"] != "ready":
        report = configuration_report(status["state"])
    else:
        try:
            bus_data = validate_bus(json.loads(args.bus_data.read_text(encoding="utf-8")))

            def fetcher(stop_id: str, route_id: str, sequence: int) -> dict:
                return fetch_arrivals(
                    stop_id, route_id, sequence, timeout=args.timeout
                )

            report = build_report(bus_data, routes, fetcher=fetcher)
        except (OSError, json.JSONDecodeError, KeyError, TypeError, ValueError) as error:
            report = configuration_report("local-data-error")
            report["error"] = f"공식 버스 스냅샷을 검증하지 못했습니다: {error}"
    print(json.dumps(report, ensure_ascii=False, indent=2) if args.json else render_text(report))
    return 0 if report.get("ok") else 1


if __name__ == "__main__":
    raise SystemExit(main())
