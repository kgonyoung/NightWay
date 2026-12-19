"""Audit and recoverably archive per-request web route artifacts.

The default command is read-only. Archive and restore operations require
explicit route IDs plus --apply; artifacts are moved, never deleted.
"""
from __future__ import annotations

import argparse
import json
import math
import os
import re
import stat
import uuid
from datetime import datetime, timezone
from pathlib import Path

from result_validation import validate_results


ROUTE_ID_PATTERN = re.compile(r"^[0-9a-f]{32}$")
KNOWN_FILES = {"results.json", "map.html", "map_online.html", "map_kakao.html", "pareto.png", "archive.json"}
DEFAULT_MAX_RESULT_BYTES = 10 * 1024 * 1024
PENDING_ROUTE_PATTERN = re.compile(r"^\.pending-[0-9a-f]{32}$")


def is_linklike(path: Path) -> bool:
    try:
        details = path.lstat()
    except OSError:
        return True
    attributes = getattr(details, "st_file_attributes", 0)
    reparse = getattr(stat, "FILE_ATTRIBUTE_REPARSE_POINT", 0x400)
    return path.is_symlink() or bool(attributes & reparse)


def load_protected_routes(path: Path) -> set[str]:
    if not path.is_file():
        return set()
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as error:
        raise ValueError("보호 목록을 읽지 못했습니다. 정리를 중단합니다.") from error
    if not isinstance(payload, dict) or payload.get("schemaVersion") != 1:
        raise ValueError("보호 목록 schemaVersion은 1이어야 합니다.")
    values = payload.get("protectedRouteIds")
    if not isinstance(values, list):
        raise ValueError("보호 목록 protectedRouteIds는 배열이어야 합니다.")
    protected = set()
    for value in values:
        if not isinstance(value, str) or not ROUTE_ID_PATTERN.fullmatch(value):
            raise ValueError("보호 목록에 잘못된 routeId가 있습니다.")
        if value in protected:
            raise ValueError("보호 목록에 중복 routeId가 있습니다.")
        protected.add(value)
    return protected


def ensure_direct_child(path: Path, parent: Path, must_exist: bool = True) -> Path:
    parent_resolved = parent.resolve()
    if must_exist and not path.exists():
        raise ValueError(f"결과 폴더가 없습니다: {path.name}")
    try:
        resolved = path.resolve(strict=must_exist)
    except OSError as error:
        raise ValueError(f"경로를 해석하지 못했습니다: {path.name}") from error
    if resolved.parent != parent_resolved:
        raise ValueError(f"결과 루트 밖 경로는 사용할 수 없습니다: {path.name}")
    return resolved


def directory_fingerprint(directory: Path) -> tuple:
    records = []
    try:
        entries = sorted(directory.iterdir(), key=lambda item: item.name)
    except OSError as error:
        raise ValueError("결과 폴더를 읽지 못했습니다.") from error
    for entry in entries:
        details = entry.lstat()
        records.append((entry.name, details.st_size, details.st_mtime_ns,
                        "link" if is_linklike(entry) else "dir" if entry.is_dir() else "file"))
    return tuple(records)


def audit_route(directory: Path, protected: set[str], now: datetime,
                max_result_bytes: int = DEFAULT_MAX_RESULT_BYTES) -> dict:
    route_id = directory.name
    issues = []
    files = []
    size_bytes = 0
    modified_ns = 0
    safe_structure = True

    if is_linklike(directory):
        issues.append("심볼릭 또는 재분석 지점")
        safe_structure = False
        entries = []
    else:
        try:
            ensure_direct_child(directory, directory.parent)
            entries = sorted(directory.iterdir(), key=lambda item: item.name)
        except (OSError, ValueError) as error:
            issues.append(str(error))
            safe_structure = False
            entries = []

    for entry in entries:
        try:
            details = entry.lstat()
        except OSError:
            issues.append(f"읽기 실패: {entry.name}")
            safe_structure = False
            continue
        modified_ns = max(modified_ns, details.st_mtime_ns)
        if is_linklike(entry) or entry.is_dir():
            issues.append(f"알 수 없는 연결/하위 항목: {entry.name}")
            safe_structure = False
            continue
        files.append(entry.name)
        size_bytes += details.st_size
        if entry.name not in KNOWN_FILES:
            issues.append(f"알 수 없는 파일: {entry.name}")
            safe_structure = False

    results_path = directory / "results.json"
    result_state = "missing"
    if results_path.is_file() and not is_linklike(results_path):
        try:
            result_size = results_path.stat().st_size
            if result_size > max_result_bytes:
                raise ValueError(f"results.json이 {max_result_bytes:,}바이트 한도를 넘었습니다.")
            validate_results(json.loads(results_path.read_text(encoding="utf-8")))
            result_state = "valid"
        except (OSError, json.JSONDecodeError, KeyError, TypeError, ValueError) as error:
            result_state = "invalid"
            issues.append(f"결과 검증 실패: {error}")
    else:
        issues.append("results.json 없음")

    last_modified = None
    age_days = None
    if modified_ns:
        modified = datetime.fromtimestamp(modified_ns / 1_000_000_000, timezone.utc)
        delta = (now - modified).total_seconds()
        last_modified = modified.isoformat(timespec="seconds")
        if delta < -300:
            issues.append("미래 파일 시각")
            safe_structure = False
        age_days = max(0.0, delta / 86400)

    is_protected = route_id in protected
    return {
        "routeId": route_id,
        "protected": is_protected,
        "resultState": result_state,
        "safeStructure": safe_structure,
        "archiveEligible": safe_structure and not is_protected,
        "sizeBytes": size_bytes,
        "lastModified": last_modified,
        "ageDays": round(age_days, 2) if age_days is not None else None,
        "files": files,
        "issues": issues,
        "fingerprint": directory_fingerprint(directory) if safe_structure else None,
    }


def audit_routes(routes_root: Path, protected_path: Path,
                 max_result_bytes: int = DEFAULT_MAX_RESULT_BYTES,
                 now: datetime | None = None) -> dict:
    if type(max_result_bytes) is not int or max_result_bytes <= 0:
        raise ValueError("결과 파일 안전 한도는 양의 정수여야 합니다.")
    protected = load_protected_routes(protected_path)
    current = now or datetime.now(timezone.utc)
    if current.utcoffset() is None:
        raise ValueError("현재 시각에는 시간대가 필요합니다.")
    if not routes_root.exists():
        report = {"generatedAt": current.isoformat(timespec="seconds"), "routes": [], "ignored": []}
        report["summary"] = summarize_audit(report)
        return report
    if not routes_root.is_dir() or is_linklike(routes_root):
        raise ValueError("결과 루트가 정상 폴더가 아닙니다.")
    routes = []
    ignored = []
    for entry in sorted(routes_root.iterdir(), key=lambda item: item.name):
        if not ROUTE_ID_PATTERN.fullmatch(entry.name):
            ignored.append({"name": entry.name, "reason": "UUID 형식이 아님"})
        elif not entry.is_dir() or is_linklike(entry):
            ignored.append({"name": entry.name, "reason": "정상 폴더가 아님"})
        else:
            routes.append(audit_route(entry, protected, current, max_result_bytes))
    report = {"generatedAt": current.isoformat(timespec="seconds"), "routes": routes, "ignored": ignored}
    report["summary"] = summarize_audit(report)
    return report


def summarize_audit(report: dict) -> dict:
    routes = report.get("routes") if isinstance(report, dict) else []
    ignored = report.get("ignored") if isinstance(report, dict) else []
    routes = routes if isinstance(routes, list) else []
    ignored = ignored if isinstance(ignored, list) else []
    return {
        "total": len(routes),
        "valid": sum(item.get("resultState") == "valid" for item in routes if isinstance(item, dict)),
        "invalid": sum(item.get("resultState") == "invalid" for item in routes if isinstance(item, dict)),
        "missing": sum(item.get("resultState") == "missing" for item in routes if isinstance(item, dict)),
        "protected": sum(item.get("protected") is True for item in routes if isinstance(item, dict)),
        "unsafe": sum(item.get("safeStructure") is False for item in routes if isinstance(item, dict)),
        "withIssues": sum(bool(item.get("issues")) for item in routes if isinstance(item, dict)),
        "ignored": len(ignored),
        "pending": sum(
            isinstance(item, dict) and isinstance(item.get("name"), str)
            and bool(PENDING_ROUTE_PATTERN.fullmatch(item["name"]))
            for item in ignored
        ),
        "totalBytes": sum(
            item.get("sizeBytes", 0) for item in routes
            if isinstance(item, dict) and type(item.get("sizeBytes", 0)) is int
        ),
    }


def validate_requested_ids(route_ids: list[str]) -> list[str]:
    if not route_ids:
        raise ValueError("하나 이상의 routeId가 필요합니다.")
    if len(route_ids) != len(set(route_ids)):
        raise ValueError("중복 routeId를 요청할 수 없습니다.")
    if any(not ROUTE_ID_PATTERN.fullmatch(value) for value in route_ids):
        raise ValueError("routeId는 32자리 소문자 16진수여야 합니다.")
    return route_ids


def write_archive_manifest(directory: Path, route_id: str, fingerprint: tuple) -> None:
    destination = directory / "archive.json"
    payload = {
        "schemaVersion": 1,
        "routeId": route_id,
        "archivedAt": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "originalLocation": f"output/routes/{route_id}",
        "filesAtAudit": [record[0] for record in fingerprint],
    }
    temporary = directory / f".archive.{uuid.uuid4().hex}.tmp"
    try:
        temporary.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        temporary.replace(destination)
    finally:
        if temporary.exists():
            temporary.unlink()


def restore_manifest_bytes(directory: Path, previous: bytes | None) -> None:
    """Restore archive.json exactly after a failed batch operation."""
    destination = directory / "archive.json"
    if previous is None:
        if destination.exists():
            destination.unlink()
        return
    temporary = directory / f".archive-rollback.{uuid.uuid4().hex}.tmp"
    try:
        temporary.write_bytes(previous)
        temporary.replace(destination)
    finally:
        if temporary.exists():
            temporary.unlink()


def archive_routes(route_ids: list[str], routes_root: Path, archive_root: Path,
                   protected_path: Path, apply: bool = False,
                   older_than_days: float | None = None) -> list[dict]:
    requested = validate_requested_ids(route_ids)
    if older_than_days is not None and (not math_is_finite(older_than_days) or older_than_days < 0):
        raise ValueError("보존 기간은 0 이상의 유한한 숫자여야 합니다.")
    report = audit_routes(routes_root, protected_path)
    by_id = {item["routeId"]: item for item in report["routes"]}
    plans = []
    for route_id in requested:
        item = by_id.get(route_id)
        if not item:
            raise ValueError(f"정상 결과 폴더가 없습니다: {route_id}")
        if item["protected"]:
            raise ValueError(f"보호된 결과는 보관할 수 없습니다: {route_id}")
        if not item["archiveEligible"]:
            raise ValueError(f"안전하지 않은 구조는 보관할 수 없습니다: {route_id}")
        if older_than_days is not None and (item["ageDays"] is None or item["ageDays"] < older_than_days):
            raise ValueError(f"보존 기간 {older_than_days}일을 채우지 않았습니다: {route_id}")
        destination = archive_root / route_id
        if destination.exists():
            raise ValueError(f"보관 대상이 이미 있습니다: {route_id}")
        plans.append({"routeId": route_id, "action": "archive", "applied": False,
                      "sizeBytes": item["sizeBytes"], "fingerprint": item["fingerprint"]})

    if not apply:
        return plans
    if archive_root.exists() and (not archive_root.is_dir() or is_linklike(archive_root)):
        raise ValueError("보관 루트가 정상 폴더가 아닙니다.")
    archive_root.mkdir(parents=True, exist_ok=True)
    moved = []
    try:
        for plan in plans:
            source = routes_root / plan["routeId"]
            ensure_direct_child(source, routes_root)
            if directory_fingerprint(source) != tuple(plan["fingerprint"]):
                raise ValueError(f"점검 후 결과가 바뀌어 보관을 중단합니다: {plan['routeId']}")
            destination = archive_root / plan["routeId"]
            ensure_direct_child(destination, archive_root, must_exist=False)
            manifest = source / "archive.json"
            previous_manifest = manifest.read_bytes() if manifest.is_file() else None
            source.replace(destination)
            moved.append((plan, source, destination, previous_manifest))
            write_archive_manifest(destination, plan["routeId"], tuple(plan["fingerprint"]))
            plan["applied"] = True
    except Exception as error:
        rollback_errors = []
        for plan, source, destination, previous_manifest in reversed(moved):
            try:
                restore_manifest_bytes(destination, previous_manifest)
                if directory_fingerprint(destination) != tuple(plan["fingerprint"]):
                    raise ValueError("이동 뒤 파일이 변경됨")
                if source.exists():
                    raise ValueError("원래 위치가 다시 생성됨")
                destination.replace(source)
                plan["applied"] = False
            except Exception as rollback_error:
                rollback_errors.append(f"{plan['routeId']}: {rollback_error}")
        if rollback_errors:
            raise ValueError(
                "배치 보관 실패 후 원상복구도 완료하지 못했습니다: " + "; ".join(rollback_errors)
            ) from error
        raise ValueError("배치 보관에 실패해 이동한 결과를 모두 원위치로 되돌렸습니다.") from error
    return plans


def restore_routes(route_ids: list[str], routes_root: Path, archive_root: Path,
                   apply: bool = False) -> list[dict]:
    requested = validate_requested_ids(route_ids)
    if not archive_root.is_dir() or is_linklike(archive_root):
        raise ValueError("보관 루트가 없거나 정상 폴더가 아닙니다.")
    plans = []
    for route_id in requested:
        source = archive_root / route_id
        ensure_direct_child(source, archive_root)
        if not source.is_dir() or is_linklike(source):
            raise ValueError(f"보관 결과가 정상 폴더가 아닙니다: {route_id}")
        destination = routes_root / route_id
        if destination.exists():
            raise ValueError(f"복구 위치에 결과가 이미 있습니다: {route_id}")
        plans.append({"routeId": route_id, "action": "restore", "applied": False,
                      "fingerprint": directory_fingerprint(source)})
    if not apply:
        return plans
    if routes_root.exists() and (not routes_root.is_dir() or is_linklike(routes_root)):
        raise ValueError("결과 루트가 정상 폴더가 아닙니다.")
    routes_root.mkdir(parents=True, exist_ok=True)
    moved = []
    try:
        for plan in plans:
            source = archive_root / plan["routeId"]
            if directory_fingerprint(source) != tuple(plan["fingerprint"]):
                raise ValueError(f"점검 후 보관 결과가 바뀌어 복구를 중단합니다: {plan['routeId']}")
            destination = routes_root / plan["routeId"]
            ensure_direct_child(destination, routes_root, must_exist=False)
            source.replace(destination)
            moved.append((plan, source, destination))
            plan["applied"] = True
    except Exception as error:
        rollback_errors = []
        for plan, source, destination in reversed(moved):
            try:
                if directory_fingerprint(destination) != tuple(plan["fingerprint"]):
                    raise ValueError("이동 뒤 파일이 변경됨")
                if source.exists():
                    raise ValueError("보관 위치가 다시 생성됨")
                destination.replace(source)
                plan["applied"] = False
            except Exception as rollback_error:
                rollback_errors.append(f"{plan['routeId']}: {rollback_error}")
        if rollback_errors:
            raise ValueError(
                "배치 복구 실패 후 원상복구도 완료하지 못했습니다: " + "; ".join(rollback_errors)
            ) from error
        raise ValueError("배치 복구에 실패해 이동한 결과를 모두 보관 위치로 되돌렸습니다.") from error
    return plans


def math_is_finite(value: object) -> bool:
    try:
        return isinstance(value, (int, float)) and math.isfinite(value)
    except (OverflowError, TypeError):
        return False


def printable_summary(report: dict) -> str:
    summary = report.get("summary") or summarize_audit(report)
    return (
        f"결과 {summary['total']:,}개 | 정상 {summary['valid']:,} | 손상 {summary['invalid']:,} | "
        f"미완료 {summary['missing']:,} | 보호 {summary['protected']:,} | "
        f"안전하지 않음 {summary['unsafe']:,} | 무시 {summary['ignored']:,} "
        f"(임시 {summary['pending']:,}) | {summary['totalBytes']:,}바이트"
    )


def printable_report(report: dict, problems_only: bool = False) -> str:
    lines = [printable_summary(report)]
    routes = report["routes"]
    if problems_only:
        routes = [
            item for item in routes
            if item["resultState"] != "valid" or not item["safeStructure"] or item["issues"]
        ]
        lines.append(f"문제 결과 {len(routes):,}개만 표시")
    lines.append("결과 ID                           상태     보호   크기       수정시각")
    for item in routes:
        lines.append(f"{item['routeId']}  {item['resultState']:<8} "
                     f"{'yes' if item['protected'] else 'no ':<5}  {item['sizeBytes']:>9,}  "
                     f"{item['lastModified'] or '-'}")
        for issue in item["issues"]:
            lines.append(f"  - {issue}")
    for item in report["ignored"]:
        lines.append(f"무시: {item['name']} ({item['reason']})")
    return "\n".join(lines)


def main() -> int:
    parser = argparse.ArgumentParser(description="NightWay 요청별 결과 점검·보관·복구")
    parser.add_argument("--routes-root", type=Path, default=Path("output/routes"))
    parser.add_argument("--archive-root", type=Path, default=Path("output/routes_archive"))
    parser.add_argument("--protected", type=Path, default=Path("data/protected_routes.json"))
    parser.add_argument("--max-result-mb", type=int, default=10)
    action = parser.add_mutually_exclusive_group()
    action.add_argument("--archive", nargs="+", metavar="ROUTE_ID")
    action.add_argument("--restore", nargs="+", metavar="ROUTE_ID")
    parser.add_argument("--older-than-days", type=float)
    parser.add_argument("--apply", action="store_true", help="dry-run 계획을 실제 이동으로 적용")
    parser.add_argument("--json", action="store_true")
    parser.add_argument("--problems-only", action="store_true", help="감사 시 손상·미완료·비정상 결과만 표시")
    parser.add_argument("--summary-only", action="store_true", help="감사 집계만 표시")
    args = parser.parse_args()
    try:
        if args.archive:
            if args.problems_only or args.summary_only:
                raise ValueError("감사 출력 옵션은 --archive와 함께 사용할 수 없습니다.")
            result = archive_routes(args.archive, args.routes_root, args.archive_root,
                                    args.protected, args.apply, args.older_than_days)
        elif args.restore:
            if args.problems_only or args.summary_only:
                raise ValueError("감사 출력 옵션은 --restore와 함께 사용할 수 없습니다.")
            if args.older_than_days is not None:
                raise ValueError("--older-than-days는 복구에 사용할 수 없습니다.")
            result = restore_routes(args.restore, args.routes_root, args.archive_root, args.apply)
        else:
            if args.apply or args.older_than_days is not None:
                raise ValueError("이동 대상 --archive 또는 --restore를 명시하세요.")
            result = audit_routes(args.routes_root, args.protected, args.max_result_mb * 1024 * 1024)
    except (OSError, ValueError) as error:
        parser.exit(1, f"오류: {error}\n")
    if args.json or args.archive or args.restore:
        if args.problems_only and isinstance(result, dict):
            result = dict(result)
            result["routes"] = [
                item for item in result["routes"]
                if item["resultState"] != "valid" or not item["safeStructure"] or item["issues"]
            ]
            result["filtered"] = True
        if args.summary_only and isinstance(result, dict):
            result = {"generatedAt": result["generatedAt"], "summary": result["summary"]}
        print(json.dumps(result, ensure_ascii=False, indent=2, default=list))
    elif args.summary_only:
        print(printable_summary(result))
    else:
        print(printable_report(result, problems_only=args.problems_only))
    if (args.archive or args.restore) and not args.apply:
        print("dry-run: 파일을 이동하지 않았습니다. 확인 후 --apply를 추가하세요.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
