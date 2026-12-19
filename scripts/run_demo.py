"""Build, verify, and launch the local NightWay demo.

The launcher keeps the demo local to 127.0.0.1, builds only when the engine is
missing or stale, runs the read-only preflight, and then opens the browser.
"""
from __future__ import annotations

import argparse
import importlib
import os
from pathlib import Path
import platform
import shutil
import socket
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.request
import webbrowser


ROOT = Path(__file__).resolve().parents[1]
ENGINE_SOURCES = (
    "main.cpp",
    "src/graph.cpp",
    "src/dijkstra.cpp",
    "src/astar.cpp",
    "src/Loader.cpp",
    "src/taxi.cpp",
    "src/route_graph.cpp",
)
ENGINE_INPUTS = ENGINE_SOURCES + tuple(
    str(path.relative_to(ROOT)).replace("\\", "/")
    for path in sorted((ROOT / "src").glob("*.h"))
) + ("third_party/nlohmann/json.hpp",)
REQUIRED_MODULES = {
    "flask": "Flask",
    "folium": "folium",
    "matplotlib": "matplotlib",
    "requests": "requests",
}


class DemoLaunchError(RuntimeError):
    """An actionable error safe to show in the demo console."""


def missing_dependencies(importer=importlib.import_module) -> list[str]:
    missing = []
    for module, package in REQUIRED_MODULES.items():
        try:
            importer(module)
        except (ImportError, OSError):
            missing.append(package)
    return missing


def engine_path(backend: str, *, root: Path = ROOT,
                system: str | None = None) -> Path:
    current_system = system or platform.system()
    suffix = ".exe" if backend == "native" and current_system == "Windows" else ""
    return root / "build" / f"nightway{suffix}"


def engine_needs_build(backend: str, *, root: Path = ROOT,
                       system: str | None = None) -> bool:
    binary = engine_path(backend, root=root, system=system)
    if not binary.is_file():
        return True
    built_at = binary.stat().st_mtime_ns
    return any(
        (root / relative).is_file() and (root / relative).stat().st_mtime_ns > built_at
        for relative in ENGINE_INPUTS
    )


def choose_backend(requested: str, *, root: Path = ROOT,
                   system: str | None = None, which=shutil.which) -> str:
    current_system = system or platform.system()
    if requested == "wsl":
        if current_system != "Windows" or which("wsl") is None:
            raise DemoLaunchError("WSL 실행기를 찾지 못했습니다. --backend native를 확인하세요.")
        return "wsl"
    if requested == "native":
        binary = engine_path("native", root=root, system=current_system)
        if not binary.is_file() and which("g++") is None:
            raise DemoLaunchError("Native g++ 컴파일러와 기존 실행 파일을 찾지 못했습니다.")
        return "native"
    if current_system == "Windows":
        native = engine_path("native", root=root, system=current_system)
        if native.is_file() and not engine_needs_build(
            "native", root=root, system=current_system
        ):
            return "native"
        if which("wsl") is not None:
            return "wsl"
        if which("g++") is not None or native.is_file():
            return "native"
        raise DemoLaunchError("WSL 또는 Native g++ 컴파일러가 필요합니다.")
    if which("g++") is not None or engine_path("native", root=root, system=current_system).is_file():
        return "native"
    raise DemoLaunchError("g++ 컴파일러와 기존 NightWay 실행 파일을 찾지 못했습니다.")


def build_command(backend: str, *, system: str | None = None) -> list[str]:
    current_system = system or platform.system()
    prefix = ["wsl"] if backend == "wsl" else []
    output = "build/nightway.exe" if backend == "native" and current_system == "Windows" else "build/nightway"
    return [
        *prefix,
        "g++",
        "-std=c++17",
        "-O2",
        "-Wall",
        "-Wextra",
        "-Wpedantic",
        "-Ithird_party",
        # Link the MinGW runtimes, including winpthread, into the Windows binary.
        *(["-static"] if backend == "native" and current_system == "Windows" else []),
        *ENGINE_SOURCES,
        "-o",
        output,
    ]


def ensure_engine(backend: str, *, rebuild: bool = False,
                  root: Path = ROOT, runner=subprocess.run) -> Path:
    binary = engine_path(backend, root=root)
    if not rebuild and not engine_needs_build(backend, root=root):
        print(f"[1/3] 탐색 엔진 준비됨: {binary.relative_to(root)}", flush=True)
        return binary
    (root / "build").mkdir(exist_ok=True)
    print(f"[1/3] 탐색 엔진 빌드 중 ({backend})...", flush=True)
    try:
        result = runner(build_command(backend), cwd=root)
    except OSError as error:
        raise DemoLaunchError(f"컴파일러를 실행하지 못했습니다: {error}") from error
    if result.returncode != 0 or not binary.is_file():
        raise DemoLaunchError("탐색 엔진 빌드에 실패했습니다. 위 컴파일 오류를 확인하세요.")
    print(f"      빌드 완료: {binary.relative_to(root)}", flush=True)
    return binary


def run_preflight(backend: str, *, root: Path = ROOT,
                  runner=subprocess.run) -> None:
    print("[2/3] 데모 준비 상태 확인 중...", flush=True)
    environment = os.environ.copy()
    environment["NIGHTWAY_BACKEND"] = backend
    try:
        result = runner(
            [sys.executable, "scripts/preflight.py"], cwd=root, env=environment
        )
    except OSError as error:
        raise DemoLaunchError(f"사전점검을 실행하지 못했습니다: {error}") from error
    if result.returncode != 0:
        raise DemoLaunchError("핵심 데모 사전점검에 실패했습니다.")


def ensure_port_available(port: int) -> None:
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as probe:
            probe.bind(("127.0.0.1", port))
    except OSError as error:
        raise DemoLaunchError(
            f"127.0.0.1:{port} 포트를 사용할 수 없습니다. "
            "실행 중인 서버를 종료하거나 --port로 다른 포트를 지정하세요."
        ) from error


def open_when_ready(url: str, *, opener=webbrowser.open,
                    attempts: int = 60, interval: float = 0.25) -> None:
    health_url = f"{url}/api/health"
    for _ in range(attempts):
        try:
            with urllib.request.urlopen(health_url, timeout=1.0) as response:
                if response.status in (200, 503):
                    opener(url)
                    return
        except (OSError, urllib.error.URLError):
            time.sleep(interval)
    print(f"WARN: 브라우저 자동 열기에 실패했습니다. 직접 여세요: {url}")


def parser() -> argparse.ArgumentParser:
    result = argparse.ArgumentParser(
        description="NightWay 최종 데모를 빌드·점검하고 로컬 웹으로 실행"
    )
    result.add_argument("--backend", choices=("auto", "native", "wsl"), default="auto")
    result.add_argument("--port", type=int, default=5000)
    result.add_argument("--rebuild", action="store_true", help="탐색 엔진 강제 재빌드")
    result.add_argument("--check-only", action="store_true", help="빌드·사전점검 후 서버는 실행하지 않음")
    result.add_argument("--no-browser", action="store_true", help="브라우저를 자동으로 열지 않음")
    return result


def main(argv=None) -> int:
    args = parser().parse_args(argv)
    if not 1024 <= args.port <= 65535:
        print("ERROR: --port는 1024~65535 범위여야 합니다.")
        return 2
    try:
        missing = missing_dependencies()
        if missing:
            packages = ", ".join(missing)
            raise DemoLaunchError(
                f"Python 패키지가 없습니다: {packages}\n"
                f"먼저 실행하세요: {sys.executable} -m pip install -r requirements.txt"
            )
        backend = choose_backend(args.backend)
        os.environ["NIGHTWAY_BACKEND"] = backend
        ensure_engine(backend, rebuild=args.rebuild)
        run_preflight(backend)
        if args.check_only:
            print("[3/3] READY: 최종 데모를 실행할 준비가 되었습니다.")
            return 0
        ensure_port_available(args.port)
        url = f"http://127.0.0.1:{args.port}"
        if not args.no_browser:
            threading.Thread(target=open_when_ready, args=(url,), daemon=True).start()
        print(f"[3/3] NightWay 데모 실행: {url}")
        print("      종료하려면 이 창에서 Ctrl+C를 누르세요.")
        os.chdir(ROOT)
        from web_app import app

        app.run(host="127.0.0.1", port=args.port, debug=False, use_reloader=False)
        return 0
    except DemoLaunchError as error:
        print(f"ERROR: {error}")
        return 1
    except KeyboardInterrupt:
        print("\nNightWay 데모를 종료했습니다.")
        return 0


if __name__ == "__main__":
    raise SystemExit(main())
