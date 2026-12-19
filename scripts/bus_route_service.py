"""Validated adapter for Seoul's route-level current service information.

The provider exposes today's route-level first/last departures and headway.
These values are advisory and are never treated as direction-specific or exact
stop departures by NightWay.
"""
from __future__ import annotations

import os
import re
import urllib.error
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET
from datetime import datetime, timezone
from zoneinfo import ZoneInfo

from secret_redaction import redact_credentials


DEFAULT_URL = "http://ws.bus.go.kr/api/rest/busRouteInfo/getRouteInfo"
OFFICIAL_SOURCE_URL = "https://data.seoul.go.kr/dataList/OA-15262/A/1/datasetView.do"
ID_PATTERN = re.compile(r"^[0-9]{1,20}$")
SUCCESS_CODES = {"0", "00", "000", "INFO-000"}
TIMESTAMP_PATTERN = re.compile(r"^[0-9]{14}$")
MAX_RESPONSE_BYTES = 2 * 1024 * 1024
SEOUL_TIMEZONE = ZoneInfo("Asia/Seoul")


class RouteServiceApiError(ValueError):
    """A safe, user-displayable route service API error."""


def route_service_api_status(environ: dict | None = None) -> dict:
    values = os.environ if environ is None else environ
    configured = bool(values.get("SEOUL_BUS_API_KEY", "").strip())
    endpoint = values.get("NIGHTWAY_SEOUL_BUS_ROUTE_INFO_URL", DEFAULT_URL).strip() or DEFAULT_URL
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
        "directionSpecific": False,
        "exactDepartures": False,
        "usedForRouting": False,
        "sourceUrl": OFFICIAL_SOURCE_URL,
    }


def _text(element: ET.Element, name: str) -> str | None:
    found = element.find(name)
    if found is None or found.text is None:
        return None
    value = found.text.strip()
    return value or None


def _required_text(element: ET.Element, name: str) -> str:
    value = _text(element, name)
    if value is None:
        raise RouteServiceApiError(f"노선 운행정보의 {name} 값이 없습니다.")
    return value


def _timestamp(element: ET.Element, name: str) -> datetime:
    value = _required_text(element, name)
    if not TIMESTAMP_PATTERN.fullmatch(value):
        raise RouteServiceApiError(f"노선 운행정보의 {name} 형식이 올바르지 않습니다.")
    try:
        parsed = datetime.strptime(value, "%Y%m%d%H%M%S")
    except ValueError as error:
        raise RouteServiceApiError(f"노선 운행정보의 {name} 시각이 올바르지 않습니다.") from error
    return parsed.replace(tzinfo=SEOUL_TIMEZONE)


def _positive_int(element: ET.Element, name: str, maximum: int) -> int:
    value = _required_text(element, name)
    try:
        parsed = int(value)
    except ValueError as error:
        raise RouteServiceApiError(f"노선 운행정보의 {name} 값이 정수가 아닙니다.") from error
    if not 1 <= parsed <= maximum:
        raise RouteServiceApiError(f"노선 운행정보의 {name} 값이 안전 범위를 벗어났습니다.")
    return parsed


def _optional_flag(element: ET.Element, name: str) -> bool | None:
    value = _text(element, name)
    if value is None:
        return None
    if value not in {"0", "1"}:
        raise RouteServiceApiError(f"노선 운행정보의 {name} 값이 0 또는 1이 아닙니다.")
    return value == "1"


def _service_minute(value: datetime) -> int:
    minute = value.hour * 60 + value.minute
    return minute + (1440 if minute < 18 * 60 else 0)


def parse_route_service_xml(payload: bytes, *, route_id: str,
                            queried_at: datetime | None = None) -> dict:
    if not payload or len(payload) > MAX_RESPONSE_BYTES:
        raise RouteServiceApiError("노선 운행정보 응답 크기가 올바르지 않습니다.")
    try:
        root = ET.fromstring(payload)
    except ET.ParseError as error:
        raise RouteServiceApiError("노선 운행정보 서버가 올바른 XML을 보내지 않았습니다.") from error

    header = root.find(".//msgHeader")
    if header is None:
        header = root.find(".//header")
    if header is not None:
        code = _text(header, "headerCd") or _text(header, "resultCode")
        message = _text(header, "headerMsg") or _text(header, "resultMsg")
        if code is not None and code not in SUCCESS_CODES:
            raise RouteServiceApiError(
                f"노선 운행정보 제공기관 오류 ({code}): {message or '상세 메시지 없음'}"
            )

    items = root.findall(".//itemList") or root.findall(".//item")
    matches = [item for item in items if _text(item, "busRouteId") == route_id]
    if len(matches) != 1:
        raise RouteServiceApiError("요청 노선과 일치하는 운행정보를 하나로 확인하지 못했습니다.")
    item = matches[0]
    first = _timestamp(item, "firstBusTm")
    last = _timestamp(item, "lastBusTm")
    first_minute = _service_minute(first)
    last_minute = _service_minute(last)
    if last_minute <= first_minute:
        last_minute += 1440
    window = last_minute - first_minute
    if not 1 <= window <= 24 * 60:
        raise RouteServiceApiError("노선 첫차·막차 운행 범위가 올바르지 않습니다.")
    current = queried_at or datetime.now(timezone.utc)
    if current.utcoffset() is None:
        raise RouteServiceApiError("조회 시각에는 시간대가 필요합니다.")

    return {
        "model": "seoul-bus-route-service-v1",
        "source": "서울시 버스노선 기본정보 항목정보",
        "sourceUrl": OFFICIAL_SOURCE_URL,
        "queriedAt": current.astimezone(timezone.utc).isoformat(timespec="seconds"),
        "routeId": route_id,
        "routeName": _required_text(item, "busRouteNm"),
        "startTerminal": _required_text(item, "stStationNm"),
        "endTerminal": _required_text(item, "edStationNm"),
        "firstProviderTimestamp": first.isoformat(timespec="seconds"),
        "lastProviderTimestamp": last.isoformat(timespec="seconds"),
        "firstDeparture": first.strftime("%H:%M"),
        "lastDeparture": last.strftime("%H:%M"),
        "serviceWindowMinutes": window,
        "headwayMinutes": _positive_int(item, "term", 180),
        "lastBusOperating": _optional_flag(item, "lastBusYn"),
        "advisoryOnly": True,
        "directionSpecific": False,
        "exactDepartures": False,
        "dayTypeKnown": False,
        "holidayKnown": False,
        "usedForRouting": False,
    }


def _validated_id(value: object) -> str:
    if not isinstance(value, str) or not ID_PATTERN.fullmatch(value):
        raise RouteServiceApiError("노선 ID는 숫자 ID여야 합니다.")
    return value


def fetch_route_service(route_id: str, *, environ: dict | None = None,
                        opener=None, timeout: float = 8.0) -> dict:
    values = os.environ if environ is None else environ
    route_id = _validated_id(route_id)
    status = route_service_api_status(values)
    if status["state"] == "key-missing":
        raise RouteServiceApiError("SEOUL_BUS_API_KEY가 설정되지 않았습니다.")
    if status["state"] == "insecure-blocked":
        raise RouteServiceApiError(
            "공식 예시 주소가 HTTP입니다. 키 전송 위험을 확인한 뒤 "
            "NIGHTWAY_ALLOW_INSECURE_BUS_API=1을 설정하세요."
        )

    endpoint = values.get("NIGHTWAY_SEOUL_BUS_ROUTE_INFO_URL", DEFAULT_URL).strip() or DEFAULT_URL
    key = values["SEOUL_BUS_API_KEY"].strip()
    query = urllib.parse.urlencode({"busRouteId": route_id})
    url = f"{endpoint}?{query}&serviceKey={urllib.parse.quote(key, safe='%')}"
    request = urllib.request.Request(url, headers={"User-Agent": "NightWay/1.0"})
    open_url = opener or urllib.request.urlopen
    try:
        with open_url(request, timeout=timeout) as response:
            length = response.headers.get("Content-Length")
            if length is not None and int(length) > MAX_RESPONSE_BYTES:
                raise RouteServiceApiError("노선 운행정보 응답이 안전 한도를 넘었습니다.")
            payload = response.read(MAX_RESPONSE_BYTES + 1)
    except RouteServiceApiError:
        raise
    except (OSError, urllib.error.URLError, ValueError) as error:
        raise RouteServiceApiError("노선 운행정보 제공기관에 연결하지 못했습니다.") from error
    try:
        return parse_route_service_xml(payload, route_id=route_id)
    except RouteServiceApiError as error:
        raise RouteServiceApiError(redact_credentials(error, key)) from error
