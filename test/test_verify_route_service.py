import json
import os
import sys
import unittest
from datetime import datetime, timezone
from pathlib import Path
from unittest import mock


ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))

from bus_route_service import RouteServiceApiError  # noqa: E402
import verify_route_service as verify  # noqa: E402


class VerifyRouteServiceTest(unittest.TestCase):
    def setUp(self):
        self.bus_data = {
            "sourceDate": "2026-11-02",
            "routes": [
                {"name": "N13", "officialRouteId": "100100593"},
                {"name": "N51", "officialRouteId": "117000002"},
            ],
        }

    @staticmethod
    def response(route_id, route_name):
        return {
            "model": "seoul-bus-route-service-v1",
            "routeId": route_id,
            "routeName": route_name,
            "startTerminal": "기점",
            "endTerminal": "종점",
            "firstDeparture": "23:30",
            "lastDeparture": "03:40",
            "headwayMinutes": 25,
            "serviceWindowMinutes": 250,
            "lastBusOperating": False,
            "advisoryOnly": True,
            "directionSpecific": False,
            "exactDepartures": False,
            "dayTypeKnown": False,
            "holidayKnown": False,
            "usedForRouting": False,
        }

    def test_report_verifies_both_routes_without_upgrading_scope(self):
        names = {"100100593": "N13", "117000002": "N51"}

        def fetcher(route_id):
            return self.response(route_id, names[route_id])

        report = verify.build_report(
            self.bus_data,
            ["N13", "N51"],
            fetcher=fetcher,
            checked_at=datetime(2026, 12, 1, tzinfo=timezone.utc),
        )

        self.assertTrue(report["ok"])
        self.assertTrue(report["advisoryOnly"])
        self.assertFalse(report["usedForRouting"])
        self.assertEqual([item["state"] for item in report["targets"]], ["ready", "ready"])
        self.assertFalse(report["targets"][0]["dayTypeKnown"])
        self.assertFalse(report["targets"][0]["holidayKnown"])

    def test_mismatched_route_fails_without_stopping_other_route(self):
        def fetcher(route_id):
            route_name = "N51" if route_id == "100100593" else "N51"
            return self.response(route_id, route_name)

        report = verify.build_report(self.bus_data, ["N13", "N51"], fetcher=fetcher)

        self.assertFalse(report["ok"])
        self.assertEqual([item["state"] for item in report["targets"]], ["error", "ready"])

    def test_report_redacts_unsafe_fetcher_error_at_output_boundary(self):
        key = "abc+123%2F%3D"

        def fetcher(route_id):
            raise RouteServiceApiError(
                "provider: abc+123/= serviceKey=abc%2B123%252F%253D"
            )

        with mock.patch.dict(os.environ, {"SEOUL_BUS_API_KEY": key}, clear=True):
            report = verify.build_report(self.bus_data, ["N13"], fetcher=fetcher)

        serialized = json.dumps(report, ensure_ascii=False)
        self.assertNotIn("abc", serialized)
        self.assertIn("[redacted]", serialized)

    def test_field_type_drift_fails_closed(self):
        drift = self.response("100100593", "N13")
        drift["headwayMinutes"] = "25"

        report = verify.build_report(
            self.bus_data, ["N13"], fetcher=lambda route_id: drift
        )

        self.assertFalse(report["ok"])
        self.assertIn("headwayMinutes", report["targets"][0]["error"])

    def test_unknown_or_duplicate_route_configuration_is_rejected(self):
        with self.assertRaisesRegex(ValueError, "하나로"):
            verify.resolve_route(self.bus_data, "N99")
        duplicate = dict(self.bus_data)
        duplicate["routes"] = self.bus_data["routes"] + [self.bus_data["routes"][0]]
        with self.assertRaisesRegex(ValueError, "하나로"):
            verify.resolve_route(duplicate, "N13")

    def test_targets_match_current_official_snapshot(self):
        snapshot = json.loads(
            (ROOT / "data" / "nightbus_official.json").read_text(encoding="utf-8")
        )

        self.assertEqual(verify.resolve_route(snapshot, "N13")["routeId"], "100100593")
        self.assertEqual(verify.resolve_route(snapshot, "N51")["routeId"], "117000002")


if __name__ == "__main__":
    unittest.main()
