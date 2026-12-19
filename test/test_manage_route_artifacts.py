import json
import os
import sys
import tempfile
import unittest
from datetime import datetime, timezone
from pathlib import Path
from unittest import mock


ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))

import manage_route_artifacts as manager  # noqa: E402
from result_fixture import results  # noqa: E402


class ManageRouteArtifactsTest(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.base = Path(self.temporary.name)
        self.routes = self.base / "routes"
        self.archive = self.base / "archive"
        self.routes.mkdir()
        self.protected = self.base / "protected.json"
        self.write_protected([])

    def tearDown(self):
        self.temporary.cleanup()

    def write_protected(self, ids):
        self.protected.write_text(json.dumps({
            "schemaVersion": 1, "protectedRouteIds": ids,
        }), encoding="utf-8")

    def make_route(self, route_id, payload=None, extras=None):
        directory = self.routes / route_id
        directory.mkdir()
        if payload is not False:
            (directory / "results.json").write_text(
                json.dumps(results() if payload is None else payload), encoding="utf-8"
            )
        for name, content in (extras or {}).items():
            (directory / name).write_bytes(content)
        return directory

    def test_audit_reports_valid_invalid_missing_protected_and_unknown(self):
        valid_id = "a" * 32
        invalid_id = "b" * 32
        missing_id = "c" * 32
        self.make_route(valid_id, extras={"map.html": b"map"})
        self.make_route(invalid_id, payload={"bad": True})
        self.make_route(missing_id, payload=False)
        (self.routes / "notes").mkdir()
        self.write_protected([valid_id])

        report = manager.audit_routes(
            self.routes, self.protected, now=datetime.now(timezone.utc)
        )
        by_id = {item["routeId"]: item for item in report["routes"]}

        self.assertEqual(by_id[valid_id]["resultState"], "valid")
        self.assertTrue(by_id[valid_id]["protected"])
        self.assertFalse(by_id[valid_id]["archiveEligible"])
        self.assertEqual(by_id[invalid_id]["resultState"], "invalid")
        self.assertTrue(by_id[invalid_id]["archiveEligible"])
        self.assertEqual(by_id[missing_id]["resultState"], "missing")
        self.assertEqual(report["ignored"], [{"name": "notes", "reason": "UUID 형식이 아님"}])
        self.assertEqual(report["summary"]["total"], 3)
        self.assertEqual(report["summary"]["valid"], 1)
        self.assertEqual(report["summary"]["invalid"], 1)
        self.assertEqual(report["summary"]["missing"], 1)
        self.assertEqual(report["summary"]["protected"], 1)
        self.assertEqual(report["summary"]["ignored"], 1)
        self.assertIn("결과 3개", manager.printable_summary(report))
        self.assertIn("문제 결과 2개만 표시", manager.printable_report(report, problems_only=True))

    def test_audit_summary_counts_pending_directories_without_treating_them_as_routes(self):
        (self.routes / (".pending-" + "f" * 32)).mkdir()
        report = manager.audit_routes(self.routes, self.protected)
        self.assertEqual(report["summary"]["total"], 0)
        self.assertEqual(report["summary"]["ignored"], 1)
        self.assertEqual(report["summary"]["pending"], 1)

    def test_dry_run_archive_moves_nothing(self):
        route_id = "d" * 32
        source = self.make_route(route_id)

        plans = manager.archive_routes(
            [route_id], self.routes, self.archive, self.protected, apply=False
        )

        self.assertTrue(source.is_dir())
        self.assertFalse(self.archive.exists())
        self.assertFalse(plans[0]["applied"])

    def test_apply_archive_and_restore_are_recoverable(self):
        route_id = "e" * 32
        self.make_route(route_id, extras={"pareto.png": b"chart"})

        archived = manager.archive_routes(
            [route_id], self.routes, self.archive, self.protected, apply=True
        )
        archived_path = self.archive / route_id
        self.assertTrue(archived[0]["applied"])
        self.assertFalse((self.routes / route_id).exists())
        self.assertTrue((archived_path / "results.json").is_file())
        manifest = json.loads((archived_path / "archive.json").read_text(encoding="utf-8"))
        self.assertEqual(manifest["routeId"], route_id)

        dry_restore = manager.restore_routes([route_id], self.routes, self.archive)
        self.assertFalse(dry_restore[0]["applied"])
        self.assertTrue(archived_path.exists())
        restored = manager.restore_routes([route_id], self.routes, self.archive, apply=True)
        self.assertTrue(restored[0]["applied"])
        self.assertTrue((self.routes / route_id / "results.json").is_file())
        self.assertFalse(archived_path.exists())

    def test_archive_batch_failure_rolls_back_every_moved_route(self):
        first_id = "a" * 31 + "1"
        second_id = "a" * 31 + "2"
        first = self.make_route(first_id)
        second = self.make_route(second_id)
        original_writer = manager.write_archive_manifest
        calls = 0

        def fail_on_second(directory, route_id, fingerprint):
            nonlocal calls
            calls += 1
            if calls == 2:
                raise OSError("simulated manifest failure")
            original_writer(directory, route_id, fingerprint)

        with mock.patch.object(manager, "write_archive_manifest", side_effect=fail_on_second):
            with self.assertRaisesRegex(ValueError, "모두 원위치"):
                manager.archive_routes(
                    [first_id, second_id], self.routes, self.archive, self.protected, apply=True
                )

        self.assertTrue((first / "results.json").is_file())
        self.assertTrue((second / "results.json").is_file())
        self.assertFalse((first / "archive.json").exists())
        self.assertFalse((second / "archive.json").exists())
        self.assertFalse((self.archive / first_id).exists())
        self.assertFalse((self.archive / second_id).exists())

    def test_restore_batch_failure_returns_every_route_to_archive(self):
        first_id = "b" * 31 + "1"
        second_id = "b" * 31 + "2"
        self.make_route(first_id)
        self.make_route(second_id)
        manager.archive_routes(
            [first_id, second_id], self.routes, self.archive, self.protected, apply=True
        )
        real_fingerprint = manager.directory_fingerprint
        second_source = self.archive / second_id
        calls_for_second = 0

        def change_second_fingerprint(directory):
            nonlocal calls_for_second
            fingerprint = real_fingerprint(directory)
            if directory == second_source:
                calls_for_second += 1
                if calls_for_second == 2:
                    return fingerprint + (("changed", 0, 0, "file"),)
            return fingerprint

        with mock.patch.object(manager, "directory_fingerprint", side_effect=change_second_fingerprint):
            with self.assertRaisesRegex(ValueError, "모두 보관 위치"):
                manager.restore_routes(
                    [first_id, second_id], self.routes, self.archive, apply=True
                )

        self.assertFalse((self.routes / first_id).exists())
        self.assertFalse((self.routes / second_id).exists())
        self.assertTrue((self.archive / first_id / "results.json").is_file())
        self.assertTrue((self.archive / second_id / "results.json").is_file())

    def test_protected_unsafe_or_too_new_route_cannot_be_archived(self):
        protected_id = "1" * 32
        unsafe_id = "2" * 32
        new_id = "3" * 32
        self.make_route(protected_id)
        self.make_route(unsafe_id, extras={"unknown.bin": b"unknown"})
        self.make_route(new_id)
        self.write_protected([protected_id])

        with self.assertRaisesRegex(ValueError, "보호된"):
            manager.archive_routes([protected_id], self.routes, self.archive, self.protected)
        with self.assertRaisesRegex(ValueError, "안전하지 않은"):
            manager.archive_routes([unsafe_id], self.routes, self.archive, self.protected)
        with self.assertRaisesRegex(ValueError, "보존 기간"):
            manager.archive_routes(
                [new_id], self.routes, self.archive, self.protected, older_than_days=1000
            )

    def test_bad_protection_manifest_stops_audit_and_actions(self):
        route_id = "4" * 32
        self.make_route(route_id)
        for payload in ("{", json.dumps({"schemaVersion": 2, "protectedRouteIds": []}),
                        json.dumps({"schemaVersion": 1, "protectedRouteIds": ["bad"]})):
            with self.subTest(payload=payload):
                self.protected.write_text(payload, encoding="utf-8")
                with self.assertRaises(ValueError):
                    manager.audit_routes(self.routes, self.protected)
                with self.assertRaises(ValueError):
                    manager.archive_routes([route_id], self.routes, self.archive, self.protected)

    def test_size_limit_future_time_and_nested_folder_fail_closed(self):
        large_id = "5" * 32
        future_id = "6" * 32
        nested_id = "7" * 32
        large = self.make_route(large_id)
        future = self.make_route(future_id)
        nested = self.make_route(nested_id)
        (nested / "nested").mkdir()
        future_timestamp = datetime(2099, 1, 1, tzinfo=timezone.utc).timestamp()
        os.utime(future / "results.json", (future_timestamp, future_timestamp))

        report = manager.audit_routes(
            self.routes,
            self.protected,
            max_result_bytes=10,
            now=datetime(2026, 11, 26, tzinfo=timezone.utc),
        )
        by_id = {item["routeId"]: item for item in report["routes"]}

        self.assertEqual(by_id[large_id]["resultState"], "invalid")
        self.assertTrue(any("한도" in issue for issue in by_id[large_id]["issues"]))
        self.assertFalse(by_id[future_id]["safeStructure"])
        self.assertTrue(any("미래" in issue for issue in by_id[future_id]["issues"]))
        self.assertFalse(by_id[nested_id]["safeStructure"])

    def test_invalid_ids_and_existing_destination_are_rejected(self):
        route_id = "8" * 32
        self.make_route(route_id)
        self.archive.mkdir()
        (self.archive / route_id).mkdir()
        with self.assertRaises(ValueError):
            manager.archive_routes(["../escape"], self.routes, self.archive, self.protected)
        with self.assertRaisesRegex(ValueError, "이미"):
            manager.archive_routes([route_id], self.routes, self.archive, self.protected)


if __name__ == "__main__":
    unittest.main()
