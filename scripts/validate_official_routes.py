from __future__ import annotations

import json
import os
import sys
from datetime import datetime, timezone
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))

import web_app  # noqa: E402


CASES = [
    ("홍대입구역 → 서울역", "SEOUL_STOP_113000414", "SEOUL_STOP_101000028"),
    ("신촌역 → 종로2가", "SEOUL_STOP_113000417", "SEOUL_STOP_100000388"),
    ("강남역 → 동대문역", "SEOUL_STOP_121000011", "SEOUL_STOP_100000365"),
    ("건대입구역 → 서울역", "SEOUL_STOP_104000124", "SEOUL_STOP_101000028"),
    ("구파발역 → 건대입구역", "SEOUL_STOP_111000025", "SEOUL_STOP_104000124"),
]


def route_names() -> dict[str, str]:
    data = json.loads((ROOT / "data" / "nightbus_official.json").read_text(encoding="utf-8"))
    return {route["id"]: route.get("name") or route["id"] for route in data["routes"]}


def ordered_routes(path: dict, names: dict[str, str]) -> list[str]:
    routes: list[str] = []
    for step in path.get("steps", []):
        route_id = step.get("routeId")
        if route_id and (not routes or routes[-1] != names.get(route_id, route_id)):
            routes.append(names.get(route_id, route_id))
    return routes


def path_summary(path: dict, names: dict[str, str]) -> dict:
    return {
        "label": path["label"],
        "costWon": path["totalCost"],
        "estimatedMinutes": path["totalTime"],
        "walkMinutes": path.get("totalWalkTime", 0),
        "busBoardings": path.get("busBoardings", 0),
        "busRoutes": ordered_routes(path, names),
        "stepCount": len(path.get("steps", [])),
        "visitedCount": path.get("visitedCount"),
    }


def main() -> None:
    os.environ.setdefault("NIGHTWAY_BACKEND", "wsl")
    names = route_names()
    source = json.loads((ROOT / "data" / "nightbus_official.json").read_text(encoding="utf-8"))
    client = web_app.app.test_client()
    results = []

    for title, start, end in CASES:
        response = client.post(
            "/api/route",
            json={"start": start, "end": end, "budget": 50000, "maxWalk": 60},
        )
        payload = response.get_json()
        if response.status_code != 200:
            raise RuntimeError(f"{title}: HTTP {response.status_code}: {payload}")
        data = payload["data"]
        paths = data.get("paths", [])
        if not paths:
            raise RuntimeError(f"{title}: no path")
        model = data.get("dataModel", {})
        if model.get("sourceKind") != "official-static-snapshot" or model.get("syntheticServices"):
            raise RuntimeError(f"{title}: non-official model: {model}")

        cheapest = min(paths, key=lambda path: (path["totalCost"], path["totalTime"]))
        fastest = min(paths, key=lambda path: (path["totalTime"], path["totalCost"]))
        results.append(
            {
                "case": title,
                "startId": start,
                "endId": end,
                "savedRouteId": payload["routeId"],
                "status": "PASS",
                "candidateCount": len(paths),
                "cheapest": path_summary(cheapest, names),
                "fastest": path_summary(fastest, names),
                "officialServiceRoutes": [
                    service["routeName"] for service in data.get("officialServiceWindows", {}).get("services", [])
                ],
            }
        )

    evidence = {
        "generatedAt": datetime.now(timezone.utc).isoformat(),
        "dataset": {
            "source": source["source"],
            "sourceUrl": source["sourceUrl"],
            "sourceDate": source["sourceDate"],
            "model": source["model"],
            "routes": len(source["routes"]),
            "stopOccurrences": sum(len(route["stops"]) for route in source["routes"]),
            "selectablePhysicalStops": len(web_app.load_nodes()),
        },
        "settings": {"budgetWon": 50000, "maxWalkMinutes": 60},
        "scope": "정적 공식 노선·정류소 순서 기반. 시간은 추정값이며 실시간 도착·대기·교통은 제외.",
        "cases": results,
    }

    output = ROOT / "output"
    output.mkdir(parents=True, exist_ok=True)
    json_path = output / "official_route_validation_20261126.json"
    md_path = output / "official_route_validation_20261126.md"
    json_path.write_text(json.dumps(evidence, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")

    lines = [
        "# NightWay 공식 경로 5개 검증 (2026-11-26)",
        "",
        f"- 데이터: {source['source']} / 기준일 {source['sourceDate']}",
        f"- 범위: {evidence['scope']}",
        "",
        "| 구간 | 결과 | 최저비용 | 최저비용 경로 | 최단시간 | 최단시간 경로 |",
        "|---|---:|---:|---|---:|---|",
    ]
    for item in results:
        cheap = item["cheapest"]
        fast = item["fastest"]
        lines.append(
            f"| {item['case']} | {item['status']} | {cheap['costWon']:,}원·{cheap['estimatedMinutes']}분 | "
            f"{' → '.join(cheap['busRoutes'])} ({cheap['busBoardings']}회 탑승) | "
            f"{fast['estimatedMinutes']}분·{fast['costWon']:,}원 | "
            f"{' → '.join(fast['busRoutes'])} ({fast['busBoardings']}회 탑승) |"
        )
    lines.extend(
        [
            "",
            "> PASS는 앱의 실제 C++ 탐색 실행, 공식 정적 데이터 모델 확인, 비어 있지 않은 경로 반환을 의미한다. 실시간 운행 가능성을 보장하지 않는다.",
        ]
    )
    md_path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    print(json_path)
    print(md_path)


if __name__ == "__main__":
    main()
