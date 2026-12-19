import json
import sys
import tempfile
import unittest
import zipfile
from datetime import datetime, timezone
from pathlib import Path
from types import SimpleNamespace


ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))

import build_demo_bundle as bundle  # noqa: E402


class BuildDemoBundleTest(unittest.TestCase):
    def fixture(self, root: Path):
        (root / "data").mkdir()
        (root / "data" / "nightbus_official.json").write_text(
            json.dumps({"sourceDate": "2026-11-02"}), encoding="utf-8"
        )
        (root / "run_demo.cmd").write_text("python scripts/run_demo.py\n", encoding="utf-8")

    def test_declared_bundle_excludes_credentials_outputs_and_tests(self):
        selected = set(bundle.REQUIRED_FILES) | set(bundle.OPTIONAL_FILES)
        self.assertNotIn(".env", selected)
        self.assertFalse(any(path.startswith("output/") for path in selected))
        self.assertFalse(any(path.startswith("test/") for path in selected))
        self.assertIn(".env.example", selected)
        self.assertIn("build/nightway", selected)

    def test_build_and_verify_small_bundle(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            self.fixture(root)
            output = root / "dist" / "NightWay-Demo-Test.zip"
            report = bundle.build_bundle(
                root,
                output,
                bundle_name="NightWay-Demo-Test",
                required_files=("run_demo.cmd", "data/nightbus_official.json"),
                optional_files=(),
                built_at=datetime(2026, 12, 1, tzinfo=timezone.utc),
            )
            verified = bundle.verify_bundle(output)

            self.assertTrue(verified["ok"])
            self.assertEqual(report["sha256"], verified["sha256"])
            self.assertFalse(verified["manifest"]["credentialsIncluded"])
            self.assertFalse(verified["manifest"]["userOutputsIncluded"])
            self.assertEqual(verified["manifest"]["sourceDate"], "2026-11-02")

    def test_existing_destination_requires_explicit_replace(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            self.fixture(root)
            output = root / "demo.zip"
            output.write_bytes(b"keep")
            with self.assertRaisesRegex(bundle.BundleError, "이미"):
                bundle.build_bundle(
                    root, output, bundle_name="demo",
                    required_files=("run_demo.cmd", "data/nightbus_official.json"),
                    optional_files=(),
                )
            self.assertEqual(output.read_bytes(), b"keep")

    def test_tampered_payload_fails_manifest_hash(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            self.fixture(root)
            output = root / "demo.zip"
            bundle.build_bundle(
                root, output, bundle_name="demo",
                required_files=("run_demo.cmd", "data/nightbus_official.json"),
                optional_files=(),
            )
            with zipfile.ZipFile(output) as original:
                manifest = original.read("demo/manifest.json")
                source = original.read("demo/data/nightbus_official.json")
            with zipfile.ZipFile(output, "w") as changed:
                changed.writestr("demo/manifest.json", manifest)
                changed.writestr("demo/data/nightbus_official.json", source)
                changed.writestr("demo/run_demo.cmd", b"tampered")

            with self.assertRaisesRegex(bundle.BundleError, "무결성"):
                bundle.verify_bundle(output)

    def test_unsafe_and_forbidden_paths_are_rejected(self):
        for value in ("../secret", "/absolute", "output/result.json", "test/a.py", ".env"):
            with self.subTest(value=value):
                with self.assertRaises(bundle.BundleError):
                    bundle.safe_relative_path(value)

    def test_smoke_check_runs_launcher_from_extracted_bundle(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            self.fixture(root)
            (root / "scripts").mkdir()
            (root / "scripts" / "run_demo.py").write_text("# fixture\n", encoding="utf-8")
            output = root / "demo.zip"
            bundle.build_bundle(
                root,
                output,
                bundle_name="demo",
                required_files=(
                    "run_demo.cmd",
                    "data/nightbus_official.json",
                    "scripts/run_demo.py",
                ),
                optional_files=(),
            )
            calls = []

            def runner(command, **kwargs):
                calls.append((command, kwargs))
                extracted = Path(kwargs["cwd"]) / "scripts" / "run_demo.py"
                self.assertTrue(extracted.is_file())
                self.assertEqual(
                    int(extracted.stat().st_mtime),
                    int((root / "scripts" / "run_demo.py").stat().st_mtime),
                )
                return SimpleNamespace(returncode=0, stdout="READY\n", stderr="")

            report = bundle.smoke_check_bundle(
                output, backend="wsl", runner=runner, python_executable="python-test"
            )

            self.assertTrue(report["ok"])
            self.assertEqual(report["backend"], "wsl")
            self.assertEqual(
                calls[0][0],
                ["python-test", "scripts/run_demo.py", "--check-only", "--backend", "wsl"],
            )
            self.assertTrue(calls[0][1]["capture_output"])

    def test_smoke_check_propagates_packaged_preflight_failure(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            self.fixture(root)
            (root / "scripts").mkdir()
            (root / "scripts" / "run_demo.py").write_text("# fixture\n", encoding="utf-8")
            output = root / "demo.zip"
            bundle.build_bundle(
                root,
                output,
                bundle_name="demo",
                required_files=(
                    "run_demo.cmd",
                    "data/nightbus_official.json",
                    "scripts/run_demo.py",
                ),
                optional_files=(),
            )

            def runner(_command, **_kwargs):
                return SimpleNamespace(returncode=1, stdout="preflight failed", stderr="")

            with self.assertRaisesRegex(bundle.BundleError, "preflight failed"):
                bundle.smoke_check_bundle(output, runner=runner)


if __name__ == "__main__":
    unittest.main()
