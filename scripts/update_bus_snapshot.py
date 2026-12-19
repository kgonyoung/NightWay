"""Safely inspect, apply, and restore official bus stop snapshots.

The importer validates one downloaded XLSX/CSV.  This module adds the update
workflow around it: deterministic comparison, drift guards, an exact backup,
atomic publication, and explicit restore.  Inspection is the default; writing
requires ``--apply``.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import sys
import uuid
from datetime import date, datetime
from pathlib import Path
from urllib.parse import urlsplit

from data_validation import validate_bus
from import_bus_routes import OFFICIAL_SOURCE_URL, build_snapshot, read_rows, save_snapshot


ROOT = Path(__file__).resolve().parents[1]
DEFAULT_DESTINATION = ROOT / "data" / "nightbus_official.json"
DEFAULT_ARCHIVE = ROOT / "data" / "bus_snapshot_archive"
DEFAULT_ROUTE_PATTERN = r"^N\d{2}$"
DEFAULT_MAX_CHANGE_RATIO = 0.20


def canonical_bytes(value: object) -> bytes:
    return json.dumps(
        value, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False
    ).encode("utf-8")


def sha256_bytes(value: bytes) -> str:
    return hashlib.sha256(value).hexdigest()


def parse_source_date(value: object, label: str = "자료 기준일") -> date:
    if not isinstance(value, str):
        raise ValueError(f"{label}은 YYYY-MM-DD 문자열이어야 합니다.")
    try:
        return datetime.strptime(value, "%Y-%m-%d").date()
    except ValueError as error:
        raise ValueError(f"{label}은 YYYY-MM-DD 형식이어야 합니다.") from error


def source_date_from_filename(path: Path) -> str | None:
    matches = re.findall(r"(?<!\d)(20\d{6})(?!\d)", path.name)
    if len(matches) != 1:
        return None
    try:
        return datetime.strptime(matches[0], "%Y%m%d").date().isoformat()
    except ValueError:
        return None


def load_snapshot(path: Path) -> tuple[dict, bytes]:
    try:
        raw = path.read_bytes()
        data = json.loads(raw.decode("utf-8"))
        validate_bus(data)
        parse_source_date(data.get("sourceDate"))
    except FileNotFoundError as error:
        raise ValueError(f"스냅샷 파일이 없습니다: {path}") from error
    except (OSError, UnicodeDecodeError, json.JSONDecodeError, TypeError, ValueError) as error:
        raise ValueError(f"스냅샷을 읽거나 검증하지 못했습니다: {path}: {error}") from error
    return data, raw


def inventory(snapshot: dict) -> dict:
    route_names = []
    route_ids = []
    stop_ids = set()
    occurrences = {}
    for route in snapshot["routes"]:
        route_id = str(route["id"])
        route_ids.append(route_id)
        route_names.append(str(route.get("name") or route_id))
        for index, stop in enumerate(route["stops"]):
            sequence = stop.get("sequence", index + 1)
            key = f"{route_id}\u001f{index}"
            occurrences[key] = (
                sequence,
                str(stop["id"]),
                str(stop["name"]),
                float(stop["lat"]),
                float(stop["lng"]),
            )
            stop_ids.add(str(stop["id"]))
    return {
        "routeIds": sorted(route_ids),
        "routeNames": sorted(route_names),
        "routeCount": len(route_ids),
        "stopOccurrences": len(occurrences),
        "uniqueStops": len(stop_ids),
        "occurrences": occurrences,
    }


def compare_snapshots(current: dict, candidate: dict) -> dict:
    old = inventory(current)
    new = inventory(candidate)
    all_occurrences = set(old["occurrences"]) | set(new["occurrences"])
    changed_occurrences = sum(
        old["occurrences"].get(key) != new["occurrences"].get(key)
        for key in all_occurrences
    )
    denominator = max(1, old["stopOccurrences"])
    added_routes = sorted(set(new["routeNames"]) - set(old["routeNames"]))
    removed_routes = sorted(set(old["routeNames"]) - set(new["routeNames"]))
    structure_changed = bool(
        added_routes
        or removed_routes
        or changed_occurrences
        or old["routeIds"] != new["routeIds"]
    )
    metadata_changed = any(
        current.get(field) != candidate.get(field)
        for field in ("sourceDate", "sourceUrl", "fare", "fareNote")
    )
    return {
        "structureChanged": structure_changed,
        "metadataChanged": metadata_changed,
        "hasChanges": structure_changed or metadata_changed,
        "routesAdded": added_routes,
        "routesRemoved": removed_routes,
        "routeCountBefore": old["routeCount"],
        "routeCountAfter": new["routeCount"],
        "stopOccurrencesBefore": old["stopOccurrences"],
        "stopOccurrencesAfter": new["stopOccurrences"],
        "uniqueStopsBefore": old["uniqueStops"],
        "uniqueStopsAfter": new["uniqueStops"],
        "changedOccurrences": changed_occurrences,
        "changedOccurrenceRatio": round(changed_occurrences / denominator, 6),
    }


def official_source_url(url: object) -> bool:
    if not isinstance(url, str):
        return False
    parsed = urlsplit(url)
    return parsed.scheme == "https" and parsed.hostname == "data.seoul.go.kr"


def update_plan(
    current: dict,
    candidate: dict,
    *,
    max_change_ratio: float = DEFAULT_MAX_CHANGE_RATIO,
    allow_route_set_change: bool = False,
    allow_large_change: bool = False,
    allow_non_newer_date: bool = False,
    today: date | None = None,
) -> dict:
    if not 0 <= max_change_ratio <= 1:
        raise ValueError("최대 변경 비율은 0과 1 사이여야 합니다.")
    changes = compare_snapshots(current, candidate)
    current_date = parse_source_date(current.get("sourceDate"), "현재 자료 기준일")
    candidate_date = parse_source_date(candidate.get("sourceDate"), "후보 자료 기준일")
    reasons = []
    if candidate_date > (today or date.today()):
        reasons.append("후보 자료 기준일이 현재 날짜보다 미래입니다.")
    if candidate_date <= current_date and changes["hasChanges"] and not allow_non_newer_date:
        reasons.append("변경된 후보의 기준일이 현재 자료보다 새롭지 않습니다.")
    if (changes["routesAdded"] or changes["routesRemoved"]) and not allow_route_set_change:
        reasons.append("노선 집합이 달라졌습니다. 노선 추가·삭제는 별도 확인이 필요합니다.")
    if changes["changedOccurrenceRatio"] > max_change_ratio and not allow_large_change:
        reasons.append(
            f"정차 순서 변경 비율 {changes['changedOccurrenceRatio']:.1%}가 "
            f"안전 한도 {max_change_ratio:.1%}를 넘었습니다."
        )
    if not official_source_url(candidate.get("sourceUrl")):
        reasons.append("후보 출처 URL이 서울 열린데이터광장 HTTPS 주소가 아닙니다.")

    if reasons:
        state = "blocked"
    elif not changes["hasChanges"]:
        state = "unchanged"
    else:
        state = "ready"
    return {
        "state": state,
        "safeToApply": state == "ready",
        "reasons": reasons,
        "currentSourceDate": current_date.isoformat(),
        "candidateSourceDate": candidate_date.isoformat(),
        "changes": changes,
    }


def build_candidate(
    source: Path,
    current: dict,
    source_date: str,
    *,
    route_pattern: str = DEFAULT_ROUTE_PATTERN,
    source_url: str = OFFICIAL_SOURCE_URL,
) -> dict:
    candidate = build_snapshot(
        read_rows(source),
        current["fare"],
        source_date,
        route_pattern=route_pattern,
        source_url=source_url,
    )
    candidate["fareNote"] = current.get("fareNote", candidate["fareNote"])
    source_bytes = source.read_bytes()
    candidate["updateProvenance"] = {
        "inputName": source.name,
        "inputBytes": len(source_bytes),
        "inputSha256": sha256_bytes(source_bytes),
    }
    return validate_bus(candidate)


def archive_current(current: dict, raw: bytes, archive_dir: Path, *, prefix: str = "before") -> Path:
    archive_dir.mkdir(parents=True, exist_ok=True)
    digest = sha256_bytes(raw)
    source_date = parse_source_date(current.get("sourceDate")).strftime("%Y%m%d")
    destination = archive_dir / f"nightbus_official_{prefix}_{source_date}_{digest[:12]}.json"
    if destination.exists():
        if destination.read_bytes() != raw:
            raise ValueError(f"같은 이름의 다른 백업 파일이 있습니다: {destination}")
        return destination
    created = False
    try:
        with destination.open("xb") as output:
            created = True
            output.write(raw)
            output.flush()
            os.fsync(output.fileno())
    except Exception:
        if created and destination.exists():
            destination.unlink()
        raise
    return destination


def save_raw_snapshot(raw: bytes, destination: Path) -> None:
    """Atomically publish already-validated bytes without changing formatting."""
    destination = destination.resolve()
    destination.parent.mkdir(parents=True, exist_ok=True)
    temporary = destination.with_name(f".{destination.name}.{uuid.uuid4().hex}.tmp")
    try:
        with temporary.open("xb") as output:
            output.write(raw)
            output.flush()
            os.fsync(output.fileno())
        temporary.replace(destination)
    finally:
        if temporary.exists():
            temporary.unlink()


def apply_candidate(candidate: dict, destination: Path, archive_dir: Path) -> Path:
    current, raw = load_snapshot(destination)
    backup = archive_current(current, raw, archive_dir)
    try:
        save_snapshot(candidate, destination, replace=True)
        published, _ = load_snapshot(destination)
        if canonical_bytes(published) != canonical_bytes(candidate):
            raise ValueError("교체 후 스냅샷 내용이 후보와 일치하지 않습니다.")
    except Exception:
        try:
            published, _ = load_snapshot(destination)
            intact = canonical_bytes(published) == canonical_bytes(current)
        except ValueError:
            intact = False
        if not intact:
            save_raw_snapshot(raw, destination)
        raise
    return backup


def restore_snapshot(backup: Path, destination: Path, archive_dir: Path) -> Path:
    restored, restored_raw = load_snapshot(backup)
    current, raw = load_snapshot(destination)
    safety_copy = archive_current(current, raw, archive_dir, prefix="before_restore")
    try:
        save_raw_snapshot(restored_raw, destination)
        published, _ = load_snapshot(destination)
        if canonical_bytes(published) != canonical_bytes(restored):
            raise ValueError("복구 후 스냅샷 내용이 백업과 일치하지 않습니다.")
    except Exception:
        try:
            published, _ = load_snapshot(destination)
            intact = canonical_bytes(published) == canonical_bytes(current)
        except ValueError:
            intact = False
        if not intact:
            save_raw_snapshot(raw, destination)
        raise
    return safety_copy


def print_summary(report: dict) -> None:
    print(f"상태: {report['state']}")
    if "currentSourceDate" in report:
        print(f"자료 기준일: {report['currentSourceDate']} → {report['candidateSourceDate']}")
    changes = report.get("changes")
    if changes:
        print(
            "노선/정차/고유 정류소: "
            f"{changes['routeCountBefore']}→{changes['routeCountAfter']} / "
            f"{changes['stopOccurrencesBefore']}→{changes['stopOccurrencesAfter']} / "
            f"{changes['uniqueStopsBefore']}→{changes['uniqueStopsAfter']}"
        )
        print(
            f"변경 정차 위치: {changes['changedOccurrences']}개 "
            f"({changes['changedOccurrenceRatio']:.1%})"
        )
    for reason in report.get("reasons", []):
        print(f"차단: {reason}")
    if report.get("backup"):
        print(f"복구본: {report['backup']}")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="서울시 공식 심야버스 스냅샷 변경 점검·교체·복구"
    )
    parser.add_argument("input", type=Path, nargs="?", help="새 공식 XLSX/CSV")
    parser.add_argument("--destination", type=Path, default=DEFAULT_DESTINATION)
    parser.add_argument("--archive-dir", type=Path, default=DEFAULT_ARCHIVE)
    parser.add_argument("--source-date", help="후보 자료 기준일 YYYY-MM-DD; 파일명의 YYYYMMDD도 인식")
    parser.add_argument("--source-url", default=OFFICIAL_SOURCE_URL)
    parser.add_argument("--route-pattern", default=DEFAULT_ROUTE_PATTERN)
    parser.add_argument("--max-change-ratio", type=float, default=DEFAULT_MAX_CHANGE_RATIO)
    parser.add_argument("--allow-route-set-change", action="store_true")
    parser.add_argument("--allow-large-change", action="store_true")
    parser.add_argument("--allow-non-newer-date", action="store_true")
    parser.add_argument("--restore", type=Path, help="검증된 JSON 백업으로 복구")
    parser.add_argument("--apply", action="store_true", help="점검 통과 후보를 실제 교체/복구")
    parser.add_argument("--json", action="store_true", help="기계 판독 JSON 보고서 출력")
    args = parser.parse_args(argv)

    try:
        destination = args.destination.resolve()
        archive_dir = args.archive_dir.resolve()
        if args.restore is not None:
            if args.input is not None:
                raise ValueError("복구할 때는 새 입력 파일을 함께 지정할 수 없습니다.")
            restored, _ = load_snapshot(args.restore)
            current, _ = load_snapshot(destination)
            report = {
                "state": "restore-ready" if args.apply else "restore-preview",
                "safeToApply": True,
                "reasons": [],
                "currentSourceDate": current["sourceDate"],
                "candidateSourceDate": restored["sourceDate"],
                "changes": compare_snapshots(current, restored),
            }
            if args.apply:
                safety_copy = restore_snapshot(args.restore, destination, archive_dir)
                report["state"] = "restored"
                report["backup"] = str(safety_copy)
        else:
            if args.input is None:
                raise ValueError("새 공식 XLSX/CSV 입력 파일이 필요합니다.")
            current, _ = load_snapshot(destination)
            source_date = args.source_date or source_date_from_filename(args.input)
            if source_date is None:
                raise ValueError("--source-date가 필요하거나 파일명에 YYYYMMDD가 하나 있어야 합니다.")
            candidate = build_candidate(
                args.input,
                current,
                source_date,
                route_pattern=args.route_pattern,
                source_url=args.source_url,
            )
            report = update_plan(
                current,
                candidate,
                max_change_ratio=args.max_change_ratio,
                allow_route_set_change=args.allow_route_set_change,
                allow_large_change=args.allow_large_change,
                allow_non_newer_date=args.allow_non_newer_date,
            )
            if args.apply and report["state"] == "ready":
                backup = apply_candidate(candidate, destination, archive_dir)
                report["state"] = "applied"
                report["backup"] = str(backup)
            elif args.apply and report["state"] == "unchanged":
                report["state"] = "unchanged"
            elif args.apply:
                report["safeToApply"] = False
        if args.json:
            print(json.dumps(report, ensure_ascii=False, indent=2))
        else:
            print_summary(report)
        return 2 if report["state"] == "blocked" else 0
    except (OSError, TypeError, ValueError) as error:
        parser.exit(1, f"오류: {error}\n")


if __name__ == "__main__":
    raise SystemExit(main())
