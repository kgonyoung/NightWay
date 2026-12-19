import json
import os
import sys
import unittest
from datetime import datetime, timezone
from pathlib import Path
from unittest import mock


ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))

from bus_arrival import ArrivalApiError  # noqa: E402
import verify_live_arrivals as verify  # noqa: E402


class VerifyLiveArrivalsTest(unittest.TestCase):
    def setUp(self):
        self.bus_data = {
            "sourceDate": "2026-11-02",
            "routes": [
                {
                    "name": "N13", "officialRouteId": "100100593",
                    "stops": [{
                        "name": "강남역", "officialStopId": "121000011", "sequence": 55,
                    }],
                },
                {
                    "name": "N51", "officialRouteId": "100100598",
                    "stops": [{
                        "name": "홍대입구역", "officialStopId": "113000422", "sequence": 31,
                    }],
                },
            ],
        }

    @staticmethod
    def response(stop_id, route_id, sequence, route_name):
        return {
            "model": "seoul-bus-arrival-v1",
            "stopId": stop_id,
            "stopName": "provider stop",
            "routeId": route_id,
            "routeName": route_name,
            "sequence": sequence,
            "providerTime": "2026-12-01 01:02:03.0",
            "arrivals": [{
                "order": 1,
                "message": "secret provider message",
                "estimatedSeconds": 420,
                "remainingStops": 3,
                "vehicleId": "123456789",
                "vehicleNumber": "서울70사1234",
                "lastBus": False,
                "arrived": False,
            }],
        }

    def test_report_keeps_field_evidence_but_redacts_provider_identifiers(self):
        route_by_id = {"100100593": "N13", "100100598": "N51"}

        def fetcher(stop_id, route_id, sequence):
            return self.response(stop_id, route_id, sequence, route_by_id[route_id])

        report = verify.build_report(
            self.bus_data,
            ["N13", "N51"],
            fetcher=fetcher,
            checked_at=datetime(2026, 12, 1, tzinfo=timezone.utc),
        )
        serialized = json.dumps(report, ensure_ascii=False)

        self.assertTrue(report["ok"])
        self.assertEqual(report["targets"][0]["arrivalCount"], 1)
        self.assertTrue(report["targets"][0]["arrivals"][0]["vehicleIdPresent"])
        self.assertNotIn("secret provider message", serialized)
        self.assertNotIn("123456789", serialized)
        self.assertNotIn("서울70사1234", serialized)
        self.assertFalse(report["privacy"]["vehicleIdentifiersIncluded"])

    def test_no_arrivals_is_inconclusive_and_provider_failure_does_not_stop_other_route(self):
        def fetcher(stop_id, route_id, sequence):
            if route_id == "100100593":
                raise ArrivalApiError("provider unavailable")
            payload = self.response(stop_id, route_id, sequence, "N51")
            payload["arrivals"] = []
            return payload

        report = verify.build_report(self.bus_data, ["N13", "N51"], fetcher=fetcher)

        self.assertFalse(report["ok"])
        self.assertEqual([item["state"] for item in report["targets"]], ["error", "no-arrivals"])

    def test_report_redacts_unsafe_fetcher_error_at_output_boundary(self):
        key = "abc+123%2F%3D"

        def fetcher(stop_id, route_id, sequence):
            raise ArrivalApiError(
                "provider: abc+123/= serviceKey=abc%2B123%252F%253D"
            )

        with mock.patch.dict(os.environ, {"SEOUL_BUS_API_KEY": key}, clear=True):
            report = verify.build_report(self.bus_data, ["N13"], fetcher=fetcher)
        serialized = json.dumps(report, ensure_ascii=False)
        self.assertNotIn("abc", serialized)
        self.assertIn("[redacted]", serialized)

    def test_mismatched_target_and_field_type_drift_fail_closed(self):
        target = verify.resolve_target(self.bus_data, "N13")
        mismatch = self.response(target["stopId"], target["routeId"], target["sequence"], "N51")
        with self.assertRaisesRegex(ValueError, "노선명"):
            verify.redact_observation(mismatch, target)

        drift = self.response(target["stopId"], target["routeId"], target["sequence"], "N13")
        drift["arrivals"][0]["estimatedSeconds"] = "420"
        with self.assertRaisesRegex(ValueError, "estimatedSeconds"):
            verify.redact_observation(drift, target)

    def test_unknown_or_duplicate_route_configuration_is_rejected(self):
        with self.assertRaisesRegex(ValueError, "대표 정류소"):
            verify.resolve_target(self.bus_data, "N99")
        duplicate = dict(self.bus_data)
        duplicate["routes"] = self.bus_data["routes"] + [self.bus_data["routes"][0]]
        with self.assertRaisesRegex(ValueError, "하나로"):
            verify.resolve_target(duplicate, "N13")

    def test_representative_targets_match_current_official_snapshot(self):
        snapshot = json.loads(
            (ROOT / "data" / "nightbus_official.json").read_text(encoding="utf-8")
        )
        n13 = verify.resolve_target(snapshot, "N13")
        n51 = verify.resolve_target(snapshot, "N51")
        self.assertEqual(
            (n13["routeId"], n13["stopId"], n13["sequence"]),
            ("100100593", "121000011", 55),
        )
        self.assertEqual(
            (n51["routeId"], n51["stopId"], n51["sequence"]),
            ("117000002", "113000422", 31),
        )


if __name__ == "__main__":
    unittest.main()
