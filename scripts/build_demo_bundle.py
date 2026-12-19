"""Create and verify a minimal, credential-free NightWay demo ZIP."""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import subprocess
import sys
from datetime import datetime, timezone
from pathlib import Path, PurePosixPath
import tempfile
import zipfile


ROOT = Path(__file__).resolve().parents[1]
REQUIRED_FILES = (
    "run_demo.cmd",
    "requirements.txt",
    ".env.example",
    "docs/DEMO_GUIDE.md",
    "build/nightway",
    "data/nightbus_official.json",
    "data/nightbus_service_windows.json",
    "data/bike_stations.json",
    "data/nightway_trip_routes.json",
    "data/goyang_places.json",
    "data/protected_routes.json",
    "main.cpp",
    "scripts/run_demo.py",
    "scripts/preflight.py",
    "scripts/manage_route_artifacts.py",
    "scripts/web_app.py",
    "scripts/bus_arrival.py",
    "scripts/bus_route_shapes.py",
    "scripts/data_validation.py",
    "scripts/result_validation.py",
    "scripts/secret_redaction.py",
    "scripts/service_window_validation.py",
    "scripts/time_validation.py",
    "scripts/kakao_map.py",
    "scripts/visualize.py",
    "scripts/build_route_cache.py",
    "scripts/road_routing.py",
    "scripts/schematic_map.py",
    "src/graph.cpp",
    "src/graph.h",
    "src/dijkstra.cpp",
    "src/dijkstra.h",
    "src/astar.cpp",
    "src/astar.h",
    "src/Loader.cpp",
    "src/loader.h",
    "src/taxi.cpp",
    "src/taxi.h",
    "src/route_graph.cpp",
    "src/route_graph.h",
    "src/alt.h",
    "src/data_validation.h",
    "src/fare.h",
    "src/geo.h",
    "src/landmarks.h",
    "src/mobility.h",
    "src/pareto.h",
    "src/search_core.h",
    "src/timetable.h",
    "src/timetable_loader.h",
    "third_party/nlohmann/json.hpp",
)
OPTIONAL_FILES = (
    "build/nightway.exe",
    "data/bus_route_shapes.json",
)
FORBIDDEN_PARTS = {".env", ".git", "__pycache__", "output", "test", "tests"}
MAX_BUNDLE_BYTES = 100 * 1024 * 1024
SMOKE_TIMEOUT_SECONDS = 180


class BundleError(ValueError):
    """A safe, actionable bundle construction or validation error."""


def sha256_bytes(payload: bytes) -> str:
    return hashlib.sha256(payload).hexdigest()


def safe_relative_path(value: str) -> PurePosixPath:
    normalized = value.replace("\\", "/")
    path = PurePosixPath(normalized)
    if (path.is_absolute() or not path.parts or ".." in path.parts
            or any(part in {"", "."} for part in path.parts)):
        raise BundleError(f"안전하지 않은 번들 경로입니다: {value}")
    if any(part.lower() in FORBIDDEN_PARTS for part in path.parts):
        raise BundleError(f"번들 제외 대상 경로입니다: {value}")
    return path


def collect_files(root: Path, required_files=REQUIRED_FILES,
                  optional_files=OPTIONAL_FILES) -> list[PurePosixPath]:
    root = root.resolve()
    selected: list[PurePosixPath] = []
    seen: set[str] = set()
    for value, required in (
        *((item, True) for item in required_files),
        *((item, False) for item in optional_files),
    ):
        relative = safe_relative_path(value)
        key = relative.as_posix().lower()
        if key in seen:
            raise BundleError(f"중복 번들 경로입니다: {relative}")
        seen.add(key)
        source = root.joinpath(*relative.parts)
        if source.is_symlink():
            raise BundleError(f"심볼릭 링크는 번들에 넣을 수 없습니다: {relative}")
        if not source.is_file():
            if required:
                raise BundleError(f"필수 데모 파일이 없습니다: {relative}")
            continue
        try:
            source.resolve().relative_to(root)
        except ValueError as error:
            raise BundleError(f"프로젝트 밖의 파일은 번들에 넣을 수 없습니다: {relative}") from error
        selected.append(relative)
    return sorted(selected, key=lambda item: item.as_posix())


def build_manifest(root: Path, files: list[PurePosixPath], *,
                   bundle_name: str, built_at: datetime | None = None) -> dict:
    timestamp = built_at or datetime.now(timezone.utc)
    if timestamp.utcoffset() is None:
        raise BundleError("번들 생성 시각에는 시간대가 필요합니다.")
    records = {}
    total = 0
    for relative in files:
        source_path = root.joinpath(*relative.parts)
        payload = source_path.read_bytes()
        total += len(payload)
        if total > MAX_BUNDLE_BYTES:
            raise BundleError("데모 번들 원본 크기가 안전 한도를 넘었습니다.")
        records[relative.as_posix()] = {
            "bytes": len(payload),
            "sha256": sha256_bytes(payload),
            # ZIP/DOS timestamps have coarse precision. Store the source
            # second explicitly so extracted demo files keep stable mtimes.
            "mtime": int(source_path.stat().st_mtime),
        }
    source = json.loads((root / "data" / "nightbus_official.json").read_text(encoding="utf-8"))
    return {
        "schemaVersion": 1,
        "bundleName": bundle_name,
        "builtAt": timestamp.astimezone(timezone.utc).isoformat(timespec="seconds"),
        "entryPoint": "run_demo.cmd",
        "sourceDate": source.get("sourceDate"),
        "credentialsIncluded": False,
        "userOutputsIncluded": False,
        "fileCount": len(records),
        "totalBytes": total,
        "files": records,
    }


def build_bundle(root: Path, destination: Path, *, bundle_name: str,
                 replace: bool = False, required_files=REQUIRED_FILES,
                 optional_files=OPTIONAL_FILES,
                 built_at: datetime | None = None) -> dict:
    root = root.resolve()
    destination = destination.resolve()
    if destination.exists() and not replace:
        raise BundleError(f"대상 ZIP이 이미 있습니다: {destination}")
    destination.parent.mkdir(parents=True, exist_ok=True)
    files = collect_files(root, required_files, optional_files)
    manifest = build_manifest(root, files, bundle_name=bundle_name, built_at=built_at)
    descriptor, temporary_name = tempfile.mkstemp(
        prefix=f".{destination.stem}-", suffix=".tmp", dir=destination.parent
    )
    os.close(descriptor)
    temporary = Path(temporary_name)
    try:
        with zipfile.ZipFile(temporary, "w", compression=zipfile.ZIP_DEFLATED, compresslevel=9) as archive:
            for relative in files:
                archive.write(
                    root.joinpath(*relative.parts),
                    f"{bundle_name}/{relative.as_posix()}",
                )
            archive.writestr(
                f"{bundle_name}/manifest.json",
                json.dumps(manifest, ensure_ascii=False, indent=2) + "\n",
            )
        os.replace(temporary, destination)
    except Exception:
        temporary.unlink(missing_ok=True)
        raise
    return {
        "path": str(destination),
        "bytes": destination.stat().st_size,
        "sha256": sha256_bytes(destination.read_bytes()),
        "manifest": manifest,
    }


def verify_bundle(path: Path) -> dict:
    if not path.is_file():
        raise BundleError(f"검증할 ZIP이 없습니다: {path}")
    if path.stat().st_size > MAX_BUNDLE_BYTES:
        raise BundleError("데모 ZIP 크기가 안전 한도를 넘었습니다.")
    try:
        with zipfile.ZipFile(path) as archive:
            names = archive.namelist()
            if len(names) != len(set(names)):
                raise BundleError("ZIP에 중복 경로가 있습니다.")
            manifest_names = [name for name in names if name.endswith("/manifest.json")]
            if len(manifest_names) != 1:
                raise BundleError("ZIP manifest.json을 하나로 확인하지 못했습니다.")
            root_name = manifest_names[0].removesuffix("/manifest.json")
            if not root_name or "/" in root_name or "\\" in root_name:
                raise BundleError("ZIP 최상위 폴더 이름이 올바르지 않습니다.")
            for name in names:
                pure = PurePosixPath(name)
                if pure.is_absolute() or ".." in pure.parts or pure.parts[0] != root_name:
                    raise BundleError(f"ZIP에 안전하지 않은 경로가 있습니다: {name}")
            manifest = json.loads(archive.read(manifest_names[0]).decode("utf-8"))
            if manifest.get("schemaVersion") != 1 or manifest.get("bundleName") != root_name:
                raise BundleError("ZIP manifest 메타데이터가 올바르지 않습니다.")
            records = manifest.get("files")
            if not isinstance(records, dict) or manifest.get("fileCount") != len(records):
                raise BundleError("ZIP manifest 파일 목록이 올바르지 않습니다.")
            expected = {f"{root_name}/{name}" for name in records}
            actual = set(names) - {manifest_names[0]}
            if actual != expected:
                raise BundleError("ZIP 파일 목록이 manifest와 다릅니다.")
            total = 0
            for relative, record in records.items():
                safe_relative_path(relative)
                payload = archive.read(f"{root_name}/{relative}")
                total += len(payload)
                if (not isinstance(record, dict)
                        or record.get("bytes") != len(payload)
                        or record.get("sha256") != sha256_bytes(payload)):
                    raise BundleError(f"ZIP 파일 무결성이 다릅니다: {relative}")
            if total != manifest.get("totalBytes") or total > MAX_BUNDLE_BYTES:
                raise BundleError("ZIP 전체 크기 기록이 올바르지 않습니다.")
    except (OSError, zipfile.BadZipFile, UnicodeDecodeError, json.JSONDecodeError) as error:
        raise BundleError(f"데모 ZIP을 읽거나 검증하지 못했습니다: {error}") from error
    return {
        "ok": True,
        "path": str(path.resolve()),
        "bytes": path.stat().st_size,
        "sha256": sha256_bytes(path.read_bytes()),
        "manifest": manifest,
    }


def extract_verified_bundle(path: Path, destination: Path) -> Path:
    """Extract verified regular files while preserving ZIP modification times."""
    verified = verify_bundle(path)
    root_name = verified["manifest"]["bundleName"]
    records = verified["manifest"]["files"]
    destination.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(path) as archive:
        for info in archive.infolist():
            unix_type = (info.external_attr >> 16) & 0o170000
            if info.is_dir() or unix_type == 0o120000:
                raise BundleError(f"ZIP에 일반 파일이 아닌 항목이 있습니다: {info.filename}")
            relative = PurePosixPath(info.filename)
            target = destination.joinpath(*relative.parts)
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(archive.read(info))
            relative_key = PurePosixPath(*relative.parts[1:]).as_posix()
            record = records.get(relative_key)
            modified_at = (
                record["mtime"]
                if isinstance(record, dict) and type(record.get("mtime")) is int
                else datetime(*info.date_time).timestamp()
            )
            os.utime(target, (modified_at, modified_at))
    return destination / root_name


def smoke_check_bundle(path: Path, *, backend: str = "auto",
                       runner=subprocess.run,
                       python_executable: str = sys.executable) -> dict:
    """Extract a verified bundle and run its own read-only demo preflight."""
    if backend not in {"auto", "native", "wsl"}:
        raise BundleError(f"지원하지 않는 스모크 점검 백엔드입니다: {backend}")
    verified = verify_bundle(path)
    launcher = "scripts/run_demo.py"
    if launcher not in verified["manifest"]["files"]:
        raise BundleError(f"스모크 점검 런처가 번들에 없습니다: {launcher}")
    try:
        with tempfile.TemporaryDirectory(prefix="nightway-bundle-smoke-") as directory:
            temporary_root = Path(directory)
            bundle_root = extract_verified_bundle(path, temporary_root)
            command = [
                python_executable,
                launcher,
                "--check-only",
                "--backend",
                backend,
            ]
            result = runner(
                command,
                cwd=bundle_root,
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                timeout=SMOKE_TIMEOUT_SECONDS,
            )
    except (OSError, subprocess.TimeoutExpired) as error:
        raise BundleError(f"압축 해제 데모 점검을 실행하지 못했습니다: {error}") from error
    if result.returncode != 0:
        details = "\n".join(
            part.strip() for part in (result.stdout, result.stderr) if part.strip()
        )
        suffix = f"\n{details}" if details else ""
        raise BundleError(f"압축 해제 데모 사전점검에 실패했습니다.{suffix}")
    return {"ok": True, "backend": backend, "check": "run_demo --check-only"}


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description="NightWay 전달용 데모 ZIP 생성·무결성 검증")
    parser.add_argument("--output", type=Path)
    parser.add_argument("--replace", action="store_true")
    parser.add_argument("--check", type=Path, help="기존 데모 ZIP만 읽기 전용 검증")
    parser.add_argument(
        "--smoke",
        action="store_true",
        help="무결성 검증 후 임시 압축 해제본에서 데모 사전점검 실행",
    )
    parser.add_argument(
        "--smoke-backend",
        choices=("auto", "native", "wsl"),
        default="auto",
        help="--smoke 실행환경 선택 (기본: auto)",
    )
    parser.add_argument("--json", action="store_true")
    args = parser.parse_args(argv)
    try:
        if args.check:
            if args.output or args.replace:
                parser.error("--check는 --output 또는 --replace와 함께 사용할 수 없습니다.")
            report = verify_bundle(args.check)
        else:
            name = f"NightWay-Demo-{datetime.now().strftime('%Y%m%d')}"
            output = args.output or ROOT / "dist" / f"{name}.zip"
            if output.suffix.lower() != ".zip":
                raise BundleError("데모 번들 대상은 .zip 파일이어야 합니다.")
            report = build_bundle(ROOT, output, bundle_name=output.stem, replace=args.replace)
            verify_bundle(output)
        if args.smoke:
            report["smoke"] = smoke_check_bundle(
                Path(report["path"]), backend=args.smoke_backend
            )
        if args.json:
            print(json.dumps(report, ensure_ascii=False, indent=2))
        else:
            print(f"NightWay demo bundle: READY")
            print(f"- 파일: {report['path']}")
            print(f"- 크기: {report['bytes']:,} bytes")
            print(f"- SHA-256: {report['sha256']}")
            print(f"- 포함 파일: {report['manifest']['fileCount']}개")
            if "smoke" in report:
                print(f"- 압축 해제 실행 점검: 통과 ({report['smoke']['backend']})")
        return 0
    except BundleError as error:
        print(f"ERROR: {error}")
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
