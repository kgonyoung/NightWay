"""Fetch, validate, and atomically publish Seoul bus route-path geometry."""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import tempfile
import time
from pathlib import Path

from bus_route_shapes import ShapeApiError, build_shape_cache, load_shape_cache, route_path_api_status
from data_validation import validate_bus


ROOT = Path(__file__).resolve().parents[1]
DEFAULT_BUS_PATH = ROOT / "data" / "nightbus_official.json"
DEFAULT_OUTPUT = ROOT / "data" / "bus_route_shapes.json"


def atomic_write(path: Path, payload: bytes) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    handle, temporary = tempfile.mkstemp(prefix=path.name + ".", suffix=".tmp", dir=path.parent)
    try:
        with os.fdopen(handle, "wb") as stream:
            stream.write(payload)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temporary, path)
    except BaseException:
        try:
            os.unlink(temporary)
        except OSError:
            pass
        raise


def backup_existing(path: Path) -> Path | None:
    if not path.is_file():
        return None
    payload = path.read_bytes()
    digest = hashlib.sha256(payload).hexdigest()[:12]
    archive = path.parent / "bus_shape_archive"
    archive.mkdir(parents=True, exist_ok=True)
    target = archive / f"bus_route_shapes_before_{digest}.json"
    if not target.exists():
        target.write_bytes(payload)
    return target


def main() -> int:
    parser = argparse.ArgumentParser(description="서울시 공식 버스 노선형상 캐시 생성")
    parser.add_argument("--bus-data", type=Path, default=DEFAULT_BUS_PATH)
    parser.add_argument("--output", type=Path, default=DEFAULT_OUTPUT)
    parser.add_argument("--apply", action="store_true", help="검증 결과를 실제 캐시 파일에 저장")
    parser.add_argument("--check", action="store_true", help="기존 캐시만 검증하고 네트워크를 사용하지 않음")
    parser.add_argument("--delay", type=float, default=0.15, help="노선별 API 호출 사이 대기 초")
    args = parser.parse_args()

    try:
        bus_data = validate_bus(json.loads(args.bus_data.read_text(encoding="utf-8")))
        if args.check:
            cache = load_shape_cache(args.output, bus_data)
            print(f"ready: {len(cache['routes'])} routes, sourceDate={cache.get('sourceDate')}")
            return 0
        status = route_path_api_status()
        if status["state"] != "ready":
            if status["state"] == "key-missing":
                raise ShapeApiError("SEOUL_BUS_API_KEY가 설정되지 않았습니다.")
            raise ShapeApiError("HTTP API 사용 전 NIGHTWAY_ALLOW_INSECURE_BUS_API=1 확인이 필요합니다.")

        calls = 0
        from bus_route_shapes import fetch_route_path

        def fetcher(route_id: str) -> dict:
            nonlocal calls
            if calls and args.delay > 0:
                time.sleep(args.delay)
            calls += 1
            print(f"fetch {calls:02d}/{len(bus_data['routes']):02d}: route {route_id}")
            return fetch_route_path(route_id)

        cache = build_shape_cache(bus_data, fetcher=fetcher)
        payload = (json.dumps(cache, ensure_ascii=False, indent=2) + "\n").encode("utf-8")
        points = sum(len(route["geometry"]) for route in cache["routes"])
        print(f"validated: {len(cache['routes'])} routes, {points:,} points")
        if not args.apply:
            print("dry-run: 저장하지 않았습니다. 검증 결과를 반영하려면 --apply를 추가하세요.")
            return 0
        backup = backup_existing(args.output)
        atomic_write(args.output, payload)
        load_shape_cache(args.output, bus_data)
        print(f"published: {args.output}")
        if backup:
            print(f"backup: {backup}")
        return 0
    except (OSError, json.JSONDecodeError, KeyError, TypeError, ValueError, ShapeApiError) as error:
        print(f"error: {error}")
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
