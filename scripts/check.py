"""Reproducible, offline build and regression suite (CMake optional).

  python scripts/check.py --build --backend wsl --integration
  python scripts/check.py --build --backend native --integration
"""
from __future__ import annotations

import argparse
import os
from pathlib import Path
import platform
import shutil
import subprocess
import sys
import time

from run_demo import build_command

ROOT = Path(__file__).resolve().parents[1]
COMMON = ["src/graph.cpp", "src/dijkstra.cpp", "src/astar.cpp"]
TARGETS = {
    "nightway": ["main.cpp", *COMMON, "src/Loader.cpp", "src/taxi.cpp", "src/route_graph.cpp"],
    "nightway_benchmark": ["benchmark.cpp", "src/graph.cpp", "src/Loader.cpp", "src/taxi.cpp", "src/route_graph.cpp"],
    "test_graph": ["test/test_graph.cpp", "src/graph.cpp"],
    "test_dijkstra": ["test/test_dijkstra.cpp", "src/graph.cpp", "src/dijkstra.cpp"],
    "test_astar": ["test/test_astar.cpp", *COMMON],
    "test_mobility": ["test/test_mobility.cpp", *COMMON],
    "test_pareto": ["test/test_pareto.cpp", *COMMON],
    "test_bus_loader": ["test/test_bus_loader.cpp", *COMMON, "src/Loader.cpp", "src/taxi.cpp"],
    "test_bike_loader": ["test/test_bike_loader.cpp", *COMMON, "src/Loader.cpp", "src/taxi.cpp"],
    "test_loader_validation": ["test/test_loader_validation.cpp", "src/graph.cpp", "src/Loader.cpp", "src/taxi.cpp"],
    "test_routing_cache": ["test/test_routing_cache.cpp", "src/graph.cpp", "src/Loader.cpp", "src/taxi.cpp"],
    "test_benchmark": ["test/test_benchmark.cpp", "src/graph.cpp"],
    "test_heuristic_cache": ["test/test_heuristic_cache.cpp", *COMMON],
    "test_alt": ["test/test_alt.cpp", "src/graph.cpp"],
    "test_timetable": ["test/test_timetable.cpp", "src/graph.cpp"],
}
FIXTURES = {"test_bus_loader": "test/fixtures/bus_boarding.json", "test_bike_loader": "test/fixtures/bike_rental.json"}


def run(label: str, command: list[str], *, env=None, input_text=None, quiet=False) -> bool:
    print(f"\n[{label}]", flush=True)
    started = time.monotonic()
    try:
        result = subprocess.run(command, cwd=ROOT, env=env, input=input_text,
                                text=True, encoding="utf-8", errors="replace",
                                capture_output=True, timeout=180)
    except (OSError, subprocess.TimeoutExpired) as error:
        print(f"FAIL: {error}", flush=True)
        return False
    if not quiet or result.returncode:
        print(result.stdout, end="")
        print(result.stderr, end="")
    print(f"{'PASS' if result.returncode == 0 else 'FAIL'} ({time.monotonic()-started:.1f}s)", flush=True)
    return result.returncode == 0


def choose_backend(requested: str) -> str:
    if requested != "auto":
        return requested
    if shutil.which("g++") and run("native JSON compiler probe", ["g++", "-std=c++17", "-Ithird_party", "-x", "c++", "-fsyntax-only", "-"],
                                  input_text="#include <nlohmann/json.hpp>\n", quiet=True):
        return "native"
    if platform.system() == "Windows" and shutil.which("wsl"):
        return "wsl"
    raise RuntimeError("g++와 nlohmann/json 헤더가 필요합니다. CMake 빌드 또는 --backend 설정을 확인하세요.")


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description="NightWay 오프라인 빌드·회귀 검사")
    parser.add_argument("--build", action="store_true", help="실행 파일과 C++ 테스트를 모두 새로 빌드")
    parser.add_argument("--backend", choices=("auto", "native", "wsl"), default="auto")
    parser.add_argument("--integration", action="store_true", help="Flask→실제 C++ 경로 검사 활성화")
    args = parser.parse_args(argv)
    try:
        backend = choose_backend(args.backend)
    except RuntimeError as error:
        print(error)
        return 1
    prefix = ["wsl"] if backend == "wsl" else []
    extension = ".exe" if backend == "native" and platform.system() == "Windows" else ""
    if args.build:
        (ROOT / "build").mkdir(exist_ok=True)
        for name, sources in TARGETS.items():
            command = build_command(backend) if name == "nightway" else [
                *prefix, "g++", "-std=c++17", "-O2", "-Wall", "-Wextra", "-Wpedantic",
                "-Ithird_party", *sources, "-o", f"build/{name}{extension}",
            ]
            if not run(f"build {name}", command):
                print("빌드 실패: 이전 실행 파일로 검사를 계속하지 않습니다.")
                return 1
    failures = []
    for name in TARGETS:
        if name in ("nightway", "nightway_benchmark"):
            continue
        executable = ROOT / "build" / f"{name}{extension}"
        if not executable.is_file():
            print(f"누락: {executable}. --build 옵션을 추가하세요.")
            failures.append(name)
            continue
        arguments = [FIXTURES[name]] if name in FIXTURES else []
        if not run(name, [*prefix, f"./build/{name}{extension}", *arguments]):
            failures.append(name)
    env = os.environ.copy()
    env["NIGHTWAY_RUN_INTEGRATION"] = "1" if args.integration else "0"
    # Pin the engine chosen here; an older native build must not mask a fresh WSL one.
    env["NIGHTWAY_BACKEND"] = backend
    if not run("Python tests", [sys.executable, "-m", "unittest", "discover", "-s", "test", "-p", "test_*.py", "-v"], env=env):
        failures.append("Python")
    if not run("JavaScript rendering", ["node", "test/test_web_render.cjs"]):
        failures.append("JavaScript")
    if not run("Offline map switching", ["node", "test/test_schematic_render.cjs"]):
        failures.append("Offline map UI")
    if not run("Autocomplete state and async races", ["node", "test/test_web_search.cjs"]):
        failures.append("Autocomplete UI")
    print(f"\n검사 결과: {'전체 통과' if not failures else '실패: ' + ', '.join(failures)}")
    return 1 if failures else 0


if __name__ == "__main__":
    raise SystemExit(main())
