import copy
import csv
import json
import sys
import tempfile
import unittest
from datetime import date
from pathlib import Path
from unittest import mock


ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))

import import_bus_routes as importer  # noqa: E402
import update_bus_snapshot as updater  # noqa: E402


HEADER = ["노선ID", "노선명", "순번", "정류소ID", "정류소명", "X좌표", "Y좌표"]
ROWS = [
    HEADER,
    ["1001", "N13", "1", "2001", "첫 정류소", "127.0", "37.5"],
    ["1001", "N13", "2", "2002", "둘째 정류소", "127.1", "37.6"],
    ["1002", "N37", "1", "2002", "둘째 정류소", "127.1", "37.6"],
    ["1002", "N37", "2", "2003", "셋째 정류소", "127.2", "37.7"],
]


def snapshot(source_date="2026-11-02"):
    data = importer.build_snapshot(ROWS, 2500, source_date)
    data["fareNote"] = "확인된 공식 요금"
    return data


class UpdateBusSnapshotTest(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.directory = Path(self.temporary.name)
        self.destination = self.directory / "nightbus_official.json"
        self.archive = self.directory / "archive"
        self.current = snapshot()
        self.destination.write_text(
            json.dumps(self.current, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
        )

    def tearDown(self):
        self.temporary.cleanup()

    def test_filename_date_and_candidate_provenance(self):
        source = self.directory / "서울시버스노선별정류소정보(20261201).csv"
        with source.open("w", encoding="utf-8-sig", newline="") as output:
            csv.writer(output).writerows(ROWS)
        self.assertEqual(updater.source_date_from_filename(source), "2026-12-01")

        candidate = updater.build_candidate(source, self.current, "2026-12-01")
        self.assertEqual(candidate["fare"], self.current["fare"])
        self.assertEqual(candidate["fareNote"], self.current["fareNote"])
        self.assertEqual(candidate["updateProvenance"]["inputName"], source.name)
        self.assertEqual(len(candidate["updateProvenance"]["inputSha256"]), 64)

    def test_unchanged_snapshot_is_noop(self):
        candidate = copy.deepcopy(self.current)
        candidate["importedAt"] = "2026-11-30T00:00:00+00:00"
        candidate["updateProvenance"] = {"inputName": "same.xlsx"}
        plan = updater.update_plan(self.current, candidate, today=date(2026, 11, 30))
        self.assertEqual(plan["state"], "unchanged")
        self.assertFalse(plan["changes"]["hasChanges"])

    def test_newer_small_change_is_ready(self):
        candidate = copy.deepcopy(self.current)
        candidate["sourceDate"] = "2026-11-20"
        candidate["routes"][0]["stops"][0]["name"] = "첫 정류소 변경"
        plan = updater.update_plan(
            self.current, candidate, max_change_ratio=0.30, today=date(2026, 11, 30)
        )
        self.assertEqual(plan["state"], "ready")
        self.assertEqual(plan["changes"]["changedOccurrences"], 1)
        self.assertEqual(plan["changes"]["changedOccurrenceRatio"], 0.25)

    def test_date_route_set_and_large_drift_are_blocked(self):
        stale = copy.deepcopy(self.current)
        stale["routes"][0]["stops"][0]["name"] = "같은 날짜 변경"
        self.assertEqual(
            updater.update_plan(stale, stale, today=date(2026, 11, 30))["state"],
            "unchanged",
        )
        stale_plan = updater.update_plan(self.current, stale, today=date(2026, 11, 30))
        self.assertEqual(stale_plan["state"], "blocked")
        self.assertTrue(any("새롭지" in reason for reason in stale_plan["reasons"]))

        route_drift = copy.deepcopy(self.current)
        route_drift["sourceDate"] = "2026-11-20"
        route_drift["routes"].pop()
        route_plan = updater.update_plan(
            self.current, route_drift, allow_large_change=True, today=date(2026, 11, 30)
        )
        self.assertTrue(any("노선 집합" in reason for reason in route_plan["reasons"]))

        large = copy.deepcopy(self.current)
        large["sourceDate"] = "2026-11-20"
        for route in large["routes"]:
            route["stops"].reverse()
        large_plan = updater.update_plan(self.current, large, today=date(2026, 11, 30))
        self.assertTrue(any("안전 한도" in reason for reason in large_plan["reasons"]))

        future = copy.deepcopy(self.current)
        future["sourceDate"] = "2026-12-01"
        future["routes"][0]["stops"][0]["name"] = "미래 변경"
        future_plan = updater.update_plan(
            self.current, future, max_change_ratio=0.30, today=date(2026, 11, 30)
        )
        self.assertTrue(any("미래" in reason for reason in future_plan["reasons"]))

    def test_nonofficial_source_is_blocked(self):
        candidate = copy.deepcopy(self.current)
        candidate["sourceDate"] = "2026-11-20"
        candidate["sourceUrl"] = "https://example.com/routes.xlsx"
        plan = updater.update_plan(self.current, candidate, today=date(2026, 11, 30))
        self.assertEqual(plan["state"], "blocked")
        self.assertTrue(any("서울 열린데이터광장" in reason for reason in plan["reasons"]))

    def test_apply_archives_exact_current_and_restore_is_recoverable(self):
        original_bytes = self.destination.read_bytes()
        candidate = copy.deepcopy(self.current)
        candidate["sourceDate"] = "2026-11-20"
        candidate["routes"][0]["stops"][0]["name"] = "첫 정류소 변경"

        backup = updater.apply_candidate(candidate, self.destination, self.archive)
        self.assertEqual(backup.read_bytes(), original_bytes)
        self.assertEqual(
            json.loads(self.destination.read_text(encoding="utf-8"))["sourceDate"],
            "2026-11-20",
        )

        safety_copy = updater.restore_snapshot(backup, self.destination, self.archive)
        self.assertTrue(safety_copy.is_file())
        restored = json.loads(self.destination.read_text(encoding="utf-8"))
        self.assertEqual(restored["sourceDate"], "2026-11-02")
        self.assertEqual(updater.canonical_bytes(restored), updater.canonical_bytes(self.current))

    def test_publish_failure_preserves_current(self):
        original = self.destination.read_bytes()
        candidate = copy.deepcopy(self.current)
        candidate["sourceDate"] = "2026-11-20"
        with mock.patch.object(
            updater, "save_snapshot", side_effect=[OSError("locked"), None]
        ), self.assertRaises(OSError):
            updater.apply_candidate(candidate, self.destination, self.archive)
        self.assertEqual(self.destination.read_bytes(), original)
        self.assertEqual(len(list(self.archive.glob("*.json"))), 1)

    def test_post_publish_mismatch_restores_previous_snapshot(self):
        original = self.destination.read_bytes()
        candidate = copy.deepcopy(self.current)
        candidate["sourceDate"] = "2026-11-20"
        real_save = importer.save_snapshot
        calls = 0

        def corrupt_first_write(value, destination, replace=False):
            nonlocal calls
            calls += 1
            if calls == 1:
                corrupted = copy.deepcopy(value)
                corrupted["sourceDate"] = "2026-11-21"
                return real_save(corrupted, destination, replace)
            return real_save(value, destination, replace)

        with mock.patch.object(updater, "save_snapshot", side_effect=corrupt_first_write), \
             self.assertRaisesRegex(ValueError, "일치하지"):
            updater.apply_candidate(candidate, self.destination, self.archive)
        self.assertEqual(calls, 1)
        self.assertEqual(self.destination.read_bytes(), original)


if __name__ == "__main__":
    unittest.main()
