"""No real Seoul API calls or real credentials in these tests."""
import json
import os
from pathlib import Path
import sys
import tempfile
import unittest
from unittest import mock
import requests

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
import fetch_bike


def row(id="ST-test"):
    return {"stationId":id, "stationName":"테스트 대여소", "stationLatitude":"37.5", "stationLongitude":"127.0",
            "rackTotCnt":"0", "parkingBikeTotCnt":"2"}


def response(rows, total=None, code="INFO-000"):
    service = {"RESULT":{"CODE":code}, "row":rows}
    if total is not None:
        service["list_total_count"] = total
    result = mock.Mock()
    result.json.return_value = {"rentBikeStatus":service}
    return result


class FetchBikeTest(unittest.TestCase):
    def setUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.destination = Path(self.directory.name) / "bike.json"
        self.destination.write_text("preserved baseline", encoding="utf-8")

    def tearDown(self):
        self.directory.cleanup()

    def assert_preserved(self):
        self.assertEqual(self.destination.read_text(encoding="utf-8"), "preserved baseline")
        self.assertEqual(list(Path(self.directory.name).glob("*.tmp")), [])

    def test_missing_key_has_clear_error(self):
        with mock.patch.dict(os.environ, {fetch_bike.API_KEY_ENV:""}), mock.patch.object(fetch_bike.requests, "get") as request:
            with self.assertRaisesRegex(RuntimeError, "환경변수"):
                fetch_bike.fetch_all_stations()
            request.assert_not_called()

    def test_paging_uses_actual_row_count(self):
        with mock.patch.object(fetch_bike, "PAGE_SIZE", 2), mock.patch.object(fetch_bike.requests, "get",
            side_effect=[response([row("a"),row("b")], 3), response([row("c")], 3)]) as request:
            rows = fetch_bike.fetch_all_stations("fake-test-key")
            self.assertEqual(len(rows), 3)
            self.assertTrue(request.call_args_list[1].args[0].endswith("/3/4/"))

    def test_auth_error_does_not_become_empty_snapshot(self):
        with mock.patch.object(fetch_bike.requests, "get", return_value=response([], code="INFO-100")):
            with self.assertRaisesRegex(RuntimeError, "INFO-100"):
                fetch_bike.fetch_all_stations("fake-test-key")
        self.assert_preserved()

    def test_network_error_does_not_echo_credential(self):
        with mock.patch.object(fetch_bike.requests, "get", side_effect=requests.HTTPError("url contains SECRET-test")):
            with self.assertRaises(RuntimeError) as error:
                fetch_bike.fetch_all_stations("SECRET-test")
            self.assertNotIn("SECRET-test", str(error.exception))

    def test_mid_fetch_total_change_fails(self):
        with mock.patch.object(fetch_bike, "PAGE_SIZE", 2), mock.patch.object(fetch_bike.requests, "get",
            side_effect=[response([row("a"),row("b")], 3), response([row("c")], 4)]):
            with self.assertRaisesRegex(RuntimeError, "바뀌었습니다"):
                fetch_bike.fetch_all_stations("fake")

    def test_empty_or_invalid_page_fails(self):
        for fake in (response([], 1), response(None, 1), response([row()], "bad"), response([row()], 0), response([row()])):
            with self.subTest(response=fake), mock.patch.object(fetch_bike.requests, "get", return_value=fake):
                with self.assertRaises(RuntimeError):
                    fetch_bike.fetch_all_stations("fake")

    def test_page_limit_fails_without_partial_write(self):
        with mock.patch.object(fetch_bike.requests, "get", return_value=response([row()], 10)):
            with self.assertRaisesRegex(RuntimeError, "안전 한도"):
                fetch_bike.fetch_all_stations("fake", max_pages=1)
        self.assert_preserved()

    def test_success_records_source_time_unknown_return(self):
        fetch_bike.save_stations([row()], self.destination, "2026-10-08T18:00:00+09:00")
        data = json.loads(self.destination.read_text(encoding="utf-8"))
        self.assertEqual(data["fetchedAt"], "2026-10-08T09:00:00+00:00")
        self.assertEqual(data["source"], "seoul-bikeList")
        self.assertFalse(data["returnAvailabilityProvided"])
        self.assertIsNone(data["stations"][0]["returnAvailable"])
        self.assertEqual(data["stations"][0]["available"], 2)

    def test_empty_or_duplicate_snapshot_preserved(self):
        for rows in ([], [row(),row()]):
            with self.subTest(rows=rows), self.assertRaises(ValueError):
                fetch_bike.save_stations(rows, self.destination)
            self.assert_preserved()

    def test_invalid_record_preserves_existing_file(self):
        for field, value in (("parkingBikeTotCnt","-1"),("rackTotCnt",1.5),("parkingBikeTotCnt",True),
                             ("stationLatitude","NaN"),("stationLongitude","181"),("stationId","")):
            value_row = row(); value_row[field] = value
            with self.subTest(field=field), self.assertRaises(ValueError):
                fetch_bike.save_stations([value_row], self.destination)
            self.assert_preserved()

    def test_timestamp_requires_timezone(self):
        with self.assertRaises(ValueError):
            fetch_bike.save_stations([row()], self.destination, "2026-10-08T18:00:00")
        self.assert_preserved()

    def test_atomic_replace_failure_preserves_destination(self):
        with mock.patch.object(Path, "replace", side_effect=OSError("simulated file lock")):
            with self.assertRaises(OSError):
                fetch_bike.save_stations([row()], self.destination)
        self.assert_preserved()


if __name__ == "__main__":
    unittest.main()
