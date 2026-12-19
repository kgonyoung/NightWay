"""Extract real-road routing requests from saved NightWay search results.

This keeps the network-dependent cache build separate from the C++ search:
saved result steps are converted into a small, deterministic request manifest,
which can then be passed to build_route_cache.py.
"""
from __future__ import annotations

import argparse
import json
import os
from pathlib import Path
import tempfile

from build_route_cache import load_requests, load_routing_nodes


MODE_MAP = {"도보": "walk", "따릉이": "bike", "택시": "taxi"}
PATH_GROUPS = ("paths", "paretoPaths", "additionalPaths")


def load_result_steps(path):
    source = Path(path)
    try:
        data = json.loads(source.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise ValueError(f"결과 파일을 읽을 수 없습니다: {source}") from exc
    if not isinstance(data, dict):
        raise ValueError(f"결과 파일 최상위 값은 객체여야 합니다: {source}")

    found_group = False
    for group_name in PATH_GROUPS:
        paths = data.get(group_name, [])
        if paths is None:
            paths = []
        if not isinstance(paths, list):
            raise ValueError(f"{source}의 {group_name}: 배열이 필요합니다.")
        found_group = found_group or bool(paths)
        for path_index, route in enumerate(paths):
            if not isinstance(route, dict) or not isinstance(route.get("steps"), list):
                raise ValueError(
                    f"{source}의 {group_name}[{path_index}].steps: 배열이 필요합니다."
                )
            for step_index, step in enumerate(route["steps"]):
                if not isinstance(step, dict):
                    raise ValueError(
                        f"{source}의 {group_name}[{path_index}].steps[{step_index}]: "
                        "객체가 필요합니다."
                    )
                yield step
    if not found_group:
        raise ValueError(f"경로가 없는 결과 파일입니다: {source}")


def movement_request(step, nodes):
    mode = MODE_MAP.get(step.get("mode"))
    if mode is None:
        return None
    start, end = step.get("from"), step.get("to")
    if not isinstance(start, str) or not start.strip():
        raise ValueError("이동 단계 from: 비어 있지 않은 문자열이 필요합니다.")
    if not isinstance(end, str) or not end.strip():
        raise ValueError("이동 단계 to: 비어 있지 않은 문자열이 필요합니다.")
    # Bike rent/return are zero-distance state changes, not road segments.
    action = step.get("bikeAction", "")
    if mode == "bike" and action in ("대여", "반납"):
        return None
    if start == end:
        return None
    if start not in nodes or end not in nodes:
        raise ValueError(f"결과의 이동 노드를 찾을 수 없습니다: {start} -> {end}")
    return {"from": start, "to": end, "mode": mode}


def collect_requests(result_paths, nodes, base_requests=None, include_reverse=False):
    requests, seen = [], set()

    def add(item):
        key = (item["from"], item["to"], item["mode"])
        if key not in seen:
            seen.add(key)
            requests.append(dict(item))

    for item in base_requests or []:
        add(item)
    base_count = len(requests)
    for result_path in result_paths:
        for step in load_result_steps(result_path):
            item = movement_request(step, nodes)
            if item is None:
                continue
            add(item)
            if include_reverse:
                add({"from": item["to"], "to": item["from"], "mode": item["mode"]})
    return requests, base_count


def write_manifest(output_path, requests):
    destination = Path(output_path)
    destination.parent.mkdir(parents=True, exist_ok=True)
    temporary = None
    payload = {"schemaVersion": 1, "requests": requests}
    try:
        with tempfile.NamedTemporaryFile(
            "w", encoding="utf-8", dir=destination.parent,
            prefix=destination.name + ".", suffix=".tmp", delete=False,
        ) as handle:
            temporary = Path(handle.name)
            json.dump(payload, handle, ensure_ascii=False, indent=2)
            handle.write("\n")
        os.replace(temporary, destination)
    except Exception:
        if temporary:
            try:
                temporary.unlink(missing_ok=True)
            except OSError:
                pass
        raise
    return payload


def build_manifest(result_paths, output_path, base_path=None,
                   nightbus_path="data/nightbus.json", bikes_path="data/bike_stations.json",
                   include_reverse=False):
    nodes = load_routing_nodes(nightbus_path, bikes_path)
    base_requests = load_requests(base_path, nodes) if base_path else []
    requests, base_count = collect_requests(
        result_paths, nodes, base_requests=base_requests, include_reverse=include_reverse,
    )
    if not requests:
        raise ValueError("추출된 routing request가 없습니다.")
    payload = write_manifest(output_path, requests)
    return payload, base_count


def main():
    parser = argparse.ArgumentParser(description="저장 결과에서 실제 도로 요청 구간 추출")
    parser.add_argument("results", nargs="+", help="NightWay 결과 JSON 파일")
    parser.add_argument("--base", default="data/routing_requests.json",
                        help="앞에 보존할 기존 요청 파일 (빈 문자열이면 사용 안 함)")
    parser.add_argument("--nightbus", default="data/nightbus.json")
    parser.add_argument("--bikes", default="data/bike_stations.json")
    parser.add_argument("--output", default="data/routing_requests_expanded.json")
    parser.add_argument("--include-reverse", action="store_true",
                        help="각 이동구간의 반대 방향도 함께 추가")
    args = parser.parse_args()
    payload, base_count = build_manifest(
        args.results, args.output, base_path=args.base or None,
        nightbus_path=args.nightbus, bikes_path=args.bikes,
        include_reverse=args.include_reverse,
    )
    total = len(payload["requests"])
    print(f"실제 도로 요청 저장: {args.output}")
    print(f"  기존 {base_count}개 + 신규 {total - base_count}개 = 총 {total}개")
    for item in payload["requests"][base_count:]:
        print(f"  + {item['from']} -> {item['to']} ({item['mode']})")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
