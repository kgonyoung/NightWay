"""
따릉이 실시간 정류소 데이터 수집
서울 열린데이터광장 bikeList API → bike_stations.json
"""

import json
import os
import math
import re
import tempfile
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import quote

import requests

ROOT = Path(__file__).resolve().parents[1]
API_KEY_ENV = "SEOUL_BIKE_API_KEY"
API_BASE_URL = "http://openapi.seoul.go.kr:8088"
PAGE_SIZE = 1000


def nonnegative_count(value):
    if isinstance(value, bool) or not isinstance(value, (str, int)) or not re.fullmatch(r"\d+", str(value)):
        raise ValueError("수량은 0 이상 정수여야 합니다.")
    return int(value)


def fetch_all_stations(api_key=None, max_pages=50):
    api_key = api_key or os.environ.get(API_KEY_ENV)
    if not api_key:
        raise RuntimeError(
            f"{API_KEY_ENV} 환경변수가 없습니다. "
            ".env.example을 참고해 서울 열린데이터광장 인증키를 설정하세요."
        )

    base_url = f"{API_BASE_URL}/{quote(api_key, safe='')}/json/bikeList"
    all_stations = []
    start = 1
    expected_total = None

    for _ in range(max_pages):
        end = start + PAGE_SIZE - 1
        url = f"{base_url}/{start}/{end}/"
        print(f"  요청: {start}~{end} ...", end=" ")

        try:
            res = requests.get(url, timeout=10)
            res.raise_for_status()
            data = res.json()
        except (requests.RequestException, ValueError):
            # HTTP exceptions often contain the credential-bearing URL. Never echo it.
            raise RuntimeError(f"따릉이 API 통신/JSON 오류 (시작 위치 {start}); 기존 자료를 보존합니다.") from None
        if not isinstance(data, dict):
            raise RuntimeError("따릉이 API 응답은 JSON 객체여야 합니다.")
        service = data.get("rentBikeStatus", {})
        if not isinstance(service, dict):
            raise RuntimeError("따릉이 API 서비스 응답 형식이 잘못되었습니다.")
        result = service.get("RESULT", data.get("RESULT", {}))
        if not isinstance(result, dict):
            raise RuntimeError("따릉이 API 결과 코드 형식이 잘못되었습니다.")
        code = result.get("CODE")
        if code != "INFO-000":
            safe_code = code if isinstance(code, str) and re.fullmatch(r"(?:INFO|ERROR)-\d{3}", code) else "unknown"
            raise RuntimeError(f"따릉이 API 실패 ({safe_code}); 기존 자료를 보존합니다.")
        if "list_total_count" in service:
            try:
                total = nonnegative_count(service["list_total_count"])
            except (ValueError, TypeError):
                raise RuntimeError("따릉이 API 전체 개수가 잘못되었습니다.") from None
            if total < 0:
                raise RuntimeError("따릉이 API 전체 개수는 음수일 수 없습니다.")
            if expected_total is None:
                expected_total = total
            elif expected_total != total:
                raise RuntimeError("수집 중 대여소 전체 개수가 바뀌었습니다. 다시 수집하세요.")
        if expected_total is None:
            raise RuntimeError("따릉이 API 전체 개수가 없어 완전한 수집인지 확인할 수 없습니다.")
        rows = service.get("row")
        if not isinstance(rows, list):
            raise RuntimeError("따릉이 API 대여소 목록이 없거나 잘못되었습니다.")
        if not rows:
            raise RuntimeError("따릉이 API 빈 페이지; 기존 자료를 보존합니다.")

        all_stations.extend(rows)
        print(f"{len(rows)}개 수신 (누적: {len(all_stations)}개)")

        if expected_total is not None:
            if len(all_stations) == expected_total:
                return all_stations
            if len(all_stations) > expected_total:
                raise RuntimeError("응답 개수가 전체 개수를 초과했습니다.")
        start += len(rows)
    raise RuntimeError("수집 페이지 안전 한도에 도달했습니다; 기존 자료를 보존합니다.")

def save_stations(stations, output_path=None, fetched_at=None):
    # Validate the complete snapshot before touching the destination file.
    result = []
    ids = set()
    for s in stations:
        try:
            record = {
                "id":   s["stationId"],
                "name": s["stationName"],
                "lat":  float(s["stationLatitude"]),
                "lng":  float(s["stationLongitude"]),
                "racks": nonnegative_count(s["rackTotCnt"]),
                "available": nonnegative_count(s["parkingBikeTotCnt"]),
                "returnAvailable": None,
            }
        except (KeyError, ValueError, TypeError, OverflowError):
            raise ValueError("따릉이 자료 필드가 잘못되었습니다; 기존 파일을 보존합니다.") from None
        if (not isinstance(record["id"], str) or not record["id"].strip()
                or record["id"] in ids or not isinstance(record["name"], str) or not record["name"].strip()
                or not math.isfinite(record["lat"]) or not math.isfinite(record["lng"])
                or not -90 <= record["lat"] <= 90 or not -180 <= record["lng"] <= 180
                or record["racks"] < 0 or record["available"] < 0):
            raise ValueError("따릉이 자료의 ID·좌표·수량이 잘못되었습니다; 기존 파일을 보존합니다.")
        ids.add(record["id"])
        result.append(record)
    if not result:
        raise ValueError("빈 따릉이 자료로 기존 파일을 교체하지 않습니다.")
    timestamp = fetched_at or datetime.now(timezone.utc).isoformat(timespec="seconds")
    try:
        parsed_time = datetime.fromisoformat(timestamp.replace("Z", "+00:00"))
        if parsed_time.utcoffset() is None:
            raise ValueError("수집시각에는 시간대가 필요합니다.")
    except (ValueError, TypeError, AttributeError):
        raise ValueError("수집시각은 시간대가 포함된 ISO 8601 형식이어야 합니다.") from None
    timestamp = parsed_time.astimezone(timezone.utc).isoformat(timespec="seconds")
    output_path = Path(output_path) if output_path is not None else ROOT / "data" / "bike_stations.json"
    output_path.parent.mkdir(parents=True, exist_ok=True)
    snapshot = {"schemaVersion": 2, "source": "seoul-bikeList", "fetchedAt": timestamp,
                "returnAvailabilityProvided": False, "stations": result, "total": len(result)}
    temporary = None
    try:
        with tempfile.NamedTemporaryFile("w", encoding="utf-8", dir=output_path.parent, suffix=".tmp", delete=False) as f:
            temporary = Path(f.name)
            json.dump(snapshot, f, ensure_ascii=False, indent=2, allow_nan=False)
            f.flush()
            os.fsync(f.fileno())
        temporary.replace(output_path)
    finally:
        if temporary is not None and temporary.exists():
            temporary.unlink()

    print(f"\n✅ 저장 완료: {output_path} ({len(result)}개 정류소)")
    return result

if __name__ == "__main__":
    print("=== 따릉이 정류소 데이터 수집 ===\n")
    try:
        print("주의: 공식 API의 기존 HTTP 주소를 사용합니다. API 키를 포함한 요청을 전송하므로 신뢰할 수 있는 네트워크에서 직접 실행하세요.")
        stations = fetch_all_stations()
        saved = save_stations(stations)
    except (RuntimeError, requests.RequestException, ValueError) as exc:
        raise SystemExit(f"오류: {exc}") from exc

    # 샘플 출력
    print("\n--- 샘플 (첫 3개) ---")
    for s in saved[:3]:
        print(f"  {s['id']} | {s['name']} | ({s['lat']}, {s['lng']}) | 대여가능: {s['available']}대")
