import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock


ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))

import run_demo  # noqa: E402


class FakeResult:
    def __init__(self, returncode=0):
        self.returncode = returncode


class RunDemoTest(unittest.TestCase):
    def test_missing_dependencies_reports_only_failed_imports(self):
        def importer(name):
            if name in {"folium", "requests"}:
                raise ImportError(name)
            return object()

        self.assertEqual(run_demo.missing_dependencies(importer), ["folium", "requests"])

    def test_engine_freshness_detects_missing_and_newer_source(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            (root / "build").mkdir()
            (root / "src").mkdir()
            for relative in run_demo.ENGINE_SOURCES:
                path = root / relative
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_text("source", encoding="utf-8")
            self.assertTrue(run_demo.engine_needs_build("wsl", root=root, system="Windows"))

            binary = root / "build" / "nightway"
            binary.write_text("binary", encoding="utf-8")
            newest = max((root / item).stat().st_mtime_ns for item in run_demo.ENGINE_SOURCES)
            os.utime(binary, ns=(newest + 10_000, newest + 10_000))
            self.assertFalse(run_demo.engine_needs_build("wsl", root=root, system="Windows"))

            source = root / run_demo.ENGINE_SOURCES[0]
            os.utime(source, ns=(newest + 20_000, newest + 20_000))
            self.assertTrue(run_demo.engine_needs_build("wsl", root=root, system="Windows"))

    def test_windows_auto_prefers_fresh_native_then_wsl(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            (root / "build").mkdir()
            native = root / "build" / "nightway.exe"
            native.write_bytes(b"exe")
            self.assertEqual(
                run_demo.choose_backend(
                    "auto", root=root, system="Windows", which=lambda name: "wsl.exe"
                ),
                "native",
            )
            native.unlink()
            self.assertEqual(
                run_demo.choose_backend(
                    "auto", root=root, system="Windows", which=lambda name: "wsl.exe"
                ),
                "wsl",
            )

    def test_build_command_and_preflight_pin_selected_backend(self):
        command = run_demo.build_command("wsl", system="Windows")
        self.assertEqual(command[:2], ["wsl", "g++"])
        self.assertEqual(command[-2:], ["-o", "build/nightway"])
        self.assertNotIn("-static", command)

        native_command = run_demo.build_command("native", system="Windows")
        self.assertIn("-static", native_command)
        self.assertEqual(native_command[-2:], ["-o", "build/nightway.exe"])

        calls = []

        def runner(command, **kwargs):
            calls.append((command, kwargs))
            return FakeResult()

        run_demo.run_preflight("wsl", runner=runner)
        self.assertEqual(calls[0][1]["env"]["NIGHTWAY_BACKEND"], "wsl")

    def test_failed_build_and_preflight_stop_launch(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            with self.assertRaisesRegex(run_demo.DemoLaunchError, "빌드에 실패"):
                run_demo.ensure_engine(
                    "wsl", rebuild=True, root=root,
                    runner=lambda *args, **kwargs: FakeResult(1),
                )
        with self.assertRaisesRegex(run_demo.DemoLaunchError, "사전점검에 실패"):
            run_demo.run_preflight(
                "wsl", runner=lambda *args, **kwargs: FakeResult(1)
            )

    def test_ready_browser_probe_opens_only_after_health_response(self):
        response = mock.MagicMock()
        response.__enter__.return_value.status = 200
        opened = []
        with mock.patch("run_demo.urllib.request.urlopen", return_value=response):
            run_demo.open_when_ready(
                "http://127.0.0.1:5000", opener=opened.append, attempts=1, interval=0
            )
        self.assertEqual(opened, ["http://127.0.0.1:5000"])

    def test_cli_rejects_privileged_or_invalid_port_before_launch(self):
        self.assertEqual(run_demo.main(["--port", "80", "--check-only"]), 2)
        self.assertEqual(run_demo.main(["--port", "70000", "--check-only"]), 2)


if __name__ == "__main__":
    unittest.main()
