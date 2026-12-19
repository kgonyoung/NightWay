"""Validated adapter for Seoul's real-time bus arrival API.

The API key stays on the server.  The adapter deliberately returns a small,
stable schema instead of forwarding the provider's large XML response.
"""
from __future__ import annotations

import os
import re
import urllib.error
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET
from datetime import datetime, timezone

from secret_redaction import redact_credentials


DEFAULT_URL = "http://ws.bus.go.kr/api/rest/arrive/getArrInfoByRoute"
OFFICIAL_SOURCE_URL = "https://data.seoul.go.kr/dataList/OA-1091/L/1/datasetView.do"
ID_PATTERN = re.compile(r"^[0-9]{1,20}$")
SUCCESS_CODES = {"0", "00", "000", "INFO-000"}
MAX_RESPONSE_BYTES = 2 * 1024 * 1024


class ArrivalApiError(ValueError):
    """A safe, user-displayable arrival API error."""


def arrival_api_status(environ: dict | None = None) -> dict:
    values = os.environ if environ is None else environ
    configured = bool(values.get("SEOUL_BUS_API_KEY", "").strip())
    endpoint = values.get("NIGHTWAY_SEOUL_BUS_ARRIVAL_URL", DEFAULT_URL).strip() or DEFAULT_URL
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
        "advisoryOnly": True,
        "usedForRouting": False,
        "sourceUrl": OFFICIAL_SOURCE_URL,
    }


def _text(element: ET.Element, name: str) -> str | None:
    found = element.find(name)
    if found is None or found.text is None:
        return None
    value = found.text.strip()
    return value or None


def _optional_nonnegative_int(element: ET.Element, name: str) -> int | None:
    value = _text(element, name)
    if value in (None, ""):
        return None
    try:
        parsed = int(value)
    except ValueError as error:
        raise ArrivalApiError(f"도착정보의 {name} 값이 정수가 아닙니다.") from error
    if parsed < 0:
        raise ArrivalApiError(f"도착정보의 {name} 값이 음수입니다.")
    return parsed


def _optional_flag(element: ET.Element, name: str) -> bool | None:
    value = _text(element, name)
    if value is None:
        return None
    if value not in {"0", "1"}:
        raise ArrivalApiError(f"도착정보의 {name} 값이 0 또는 1이 아닙니다.")
    return value == "1"


def parse_arrival_xml(payload: bytes, *, stop_id: str, route_id: str,
                      sequence: int, queried_at: datetime | None = None) -> dict:
    if not payload or len(payload) > MAX_RESPONSE_BYTES:
        raise ArrivalApiError("도착정보 응답 크기가 올바르지 않습니다.")
    try:
        root = ET.fromstring(payload)
    except ET.ParseError as error:
        raise ArrivalApiError("도착정보 서버가 올바른 XML을 보내지 않았습니다.") from error

    header = root.find(".//msgHeader")
    if header is None:
        header = root.find(".//header")
    if header is not None:
        code = _text(header, "headerCd") or _text(header, "resultCode")
        message = _text(header, "headerMsg") or _text(header, "resultMsg")
        if code is not None and code not in SUCCESS_CODES:
            raise ArrivalApiError(f"도착정보 제공기관 오류 ({code}): {message or '상세 메시지 없음'}")

    items = root.findall(".//itemList")
    if not items:
        items = root.findall(".//item")
    arrivals = []
    stop_name = None
    route_name = None
    provider_time = None
    for item in items:
        stop_name = stop_name or _text(item, "stNm") or _text(item, "stationNm")
        route_name = route_name or _text(item, "rtNm") or _text(item, "busRouteAbrv")
        provider_time = provider_time or _text(item, "mkTm")
        for order in (1, 2):
            message = _text(item, f"arrmsg{order}")
            vehicle_id = _text(item, f"vehId{order}")
            estimated = _optional_nonnegative_int(item, f"traTime{order}")
            remaining = _optional_nonnegative_int(item, f"reride_Num{order}")
            if message is None and vehicle_id is None and estimated is None and remaining is None:
                continue
            arrivals.append({
                "order": order,
                "message": message,
                "estimatedSeconds": estimated,
                "remainingStops": remaining,
                "vehicleId": vehicle_id,
                "vehicleNumber": _text(item, f"plainNo{order}"),
                "lastBus": _optional_flag(item, f"isLast{order}"),
                "arrived": _optional_flag(item, f"isArrive{order}"),
            })

    current = queried_at or datetime.now(timezone.utc)
    if current.utcoffset() is None:
        raise ArrivalApiError("조회 시각에는 시간대가 필요합니다.")
    return {
        "model": "seoul-bus-arrival-v1",
        "source": "서울시 버스도착 정보 조회",
        "sourceUrl": OFFICIAL_SOURCE_URL,
        "queriedAt": current.astimezone(timezone.utc).isoformat(timespec="seconds"),
        "providerTime": provider_time,
        "stopId": stop_id,
        "stopName": stop_name,
        "routeId": route_id,
        "routeName": route_name,
        "sequence": sequence,
        "advisoryOnly": True,
        "usedForRouting": False,
        "arrivals": arrivals,
    }


def _validated_id(value: object, label: str) -> str:
    if not isinstance(value, str) or not ID_PATTERN.fullmatch(value):
        raise ArrivalApiError(f"{label}는 숫자 ID여야 합니다.")
    return value


def fetch_arrivals(stop_id: str, route_id: str, sequence: int, *,
                   environ: dict | None = None, opener=None, timeout: float = 8.0) -> dict:
    values = os.environ if environ is None else environ
    stop_id = _validated_id(stop_id, "정류소 ID")
    route_id = _validated_id(route_id, "노선 ID")
    if type(sequence) is not int or sequence <= 0:
        raise ArrivalApiError("정류 순번은 양의 정수여야 합니다.")

    status = arrival_api_status(values)
    if status["state"] == "key-missing":
        raise ArrivalApiError("SEOUL_BUS_API_KEY가 설정되지 않았습니다.")
    if status["state"] == "insecure-blocked":
        raise ArrivalApiError(
            "공식 예시 주소가 HTTP입니다. 키 전송 위험을 확인한 뒤 "
            "NIGHTWAY_ALLOW_INSECURE_BUS_API=1을 설정하세요."
        )

    endpoint = values.get("NIGHTWAY_SEOUL_BUS_ARRIVAL_URL", DEFAULT_URL).strip() or DEFAULT_URL
    key = values["SEOUL_BUS_API_KEY"].strip()
    query = urllib.parse.urlencode({
        "stId": stop_id,
        "busRouteId": route_id,
        "ord": sequence,
    })
    # Public-data keys are sometimes issued already percent-encoded. Preserve
    # percent escapes while encoding raw '+' and '=' characters safely.
    url = f"{endpoint}?{query}&serviceKey={urllib.parse.quote(key, safe='%')}"
    request = urllib.request.Request(url, headers={"User-Agent": "NightWay/1.0"})
    open_url = opener or urllib.request.urlopen
    try:
        with open_url(request, timeout=timeout) as response:
            length = response.headers.get("Content-Length")
            if length is not None and int(length) > MAX_RESPONSE_BYTES:
                raise ArrivalApiError("도착정보 응답이 안전 한도를 넘었습니다.")
            payload = response.read(MAX_RESPONSE_BYTES + 1)
    except ArrivalApiError:
        raise
    except (OSError, urllib.error.URLError, ValueError) as error:
        raise ArrivalApiError("도착정보 제공기관에 연결하지 못했습니다.") from error
    try:
        return parse_arrival_xml(
            payload,
            stop_id=stop_id,
            route_id=route_id,
            sequence=sequence,
        )
    except ArrivalApiError as error:
        raise ArrivalApiError(redact_credentials(error, key)) from error
