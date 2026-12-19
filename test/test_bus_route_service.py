import sys
import unittest
from datetime import datetime, timezone
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))

import bus_route_service as service  # noqa: E402


class FakeResponse:
    def __init__(self, payload, headers=None):
        self.payload = payload
        self.headers = headers or {}

    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False

    def read(self, limit):
        return self.payload


SUCCESS_XML = """<?xml version="1.0" encoding="UTF-8"?>
<ServiceResult>
  <msgHeader><headerCd>0</headerCd><headerMsg>normal service</headerMsg></msgHeader>
  <msgBody><itemList>
    <busRouteId>100100593</busRouteId><busRouteNm>N13</busRouteNm>
    <stStationNm>상계동</stStationNm><edStationNm>장지동</edStationNm>
    <firstBusTm>20261201233000</firstBusTm><lastBusTm>20261202034000</lastBusTm>
    <term>25</term><lastBusYn>0</lastBusYn>
  </itemList></msgBody>
</ServiceResult>""".encode("utf-8")


class BusRouteServiceTest(unittest.TestCase):
    def test_parses_route_level_service_window_as_advisory_only(self):
        data = service.parse_route_service_xml(
            SUCCESS_XML,
            route_id="100100593",
            queried_at=datetime(2026, 12, 1, tzinfo=timezone.utc),
        )

        self.assertEqual((data["routeName"], data["routeId"]), ("N13", "100100593"))
        self.assertEqual((data["firstDeparture"], data["lastDeparture"]), ("23:30", "03:40"))
        self.assertEqual(data["serviceWindowMinutes"], 250)
        self.assertEqual(data["headwayMinutes"], 25)
        self.assertFalse(data["lastBusOperating"])
        self.assertTrue(data["advisoryOnly"])
        self.assertFalse(data["directionSpecific"])
        self.assertFalse(data["exactDepartures"])
        self.assertFalse(data["dayTypeKnown"])
        self.assertFalse(data["holidayKnown"])
        self.assertFalse(data["usedForRouting"])

    def test_normalizes_same_provider_date_across_midnight(self):
        same_date = SUCCESS_XML.replace(
            b"20261202034000", b"20261201034000"
        )

        data = service.parse_route_service_xml(same_date, route_id="100100593")

        self.assertEqual(data["serviceWindowMinutes"], 250)

    def test_malformed_fields_and_ambiguous_matches_fail_closed(self):
        bad_timestamp = SUCCESS_XML.replace(b"20261201233000", b"20261201236000")
        bad_headway = SUCCESS_XML.replace(b"<term>25</term>", b"<term>0</term>")
        for payload, expected in (
            (bad_timestamp, "firstBusTm"),
            (bad_headway, "term"),
        ):
            with self.subTest(expected=expected):
                with self.assertRaisesRegex(service.RouteServiceApiError, expected):
                    service.parse_route_service_xml(payload, route_id="100100593")

        item = SUCCESS_XML.split(b"<itemList>", 1)[1].split(b"</itemList>", 1)[0]
        duplicate = SUCCESS_XML.replace(
            b"</msgBody>", b"<itemList>" + item + b"</itemList></msgBody>"
        )
        with self.assertRaisesRegex(service.RouteServiceApiError, "하나로"):
            service.parse_route_service_xml(duplicate, route_id="100100593")
        with self.assertRaisesRegex(service.RouteServiceApiError, "하나로"):
            service.parse_route_service_xml(SUCCESS_XML, route_id="999")

    def test_configuration_requires_key_and_explicit_http_consent(self):
        self.assertEqual(service.route_service_api_status({})["state"], "key-missing")
        self.assertEqual(
            service.route_service_api_status({"SEOUL_BUS_API_KEY": "secret"})["state"],
            "insecure-blocked",
        )
        ready = service.route_service_api_status({
            "SEOUL_BUS_API_KEY": "secret",
            "NIGHTWAY_ALLOW_INSECURE_BUS_API": "1",
        })
        self.assertEqual(ready["state"], "ready")

    def test_invalid_route_identifier_fails_before_network(self):
        values = {
            "SEOUL_BUS_API_KEY": "secret",
            "NIGHTWAY_ALLOW_INSECURE_BUS_API": "1",
        }
        with self.assertRaisesRegex(service.RouteServiceApiError, "숫자 ID"):
            service.fetch_route_service("N13", environ=values)

    def test_provider_error_cannot_reflect_raw_or_encoded_api_key(self):
        key = "abc+123%2F%3D"
        reflected = "abc+123/= | abc%2B123%252F%253D | serviceKey=abc%2B123%252F%253D"
        payload = (
            "<ServiceResult><msgHeader><headerCd>4</headerCd><headerMsg>"
            + reflected
            + "</headerMsg></msgHeader></ServiceResult>"
        ).encode()
        values = {
            "SEOUL_BUS_API_KEY": key,
            "NIGHTWAY_ALLOW_INSECURE_BUS_API": "1",
        }

        with self.assertRaises(service.RouteServiceApiError) as raised:
            service.fetch_route_service(
                "100100593",
                environ=values,
                opener=lambda request, timeout: FakeResponse(payload),
            )

        message = str(raised.exception)
        self.assertNotIn("abc", message)
        self.assertIn("[redacted]", message)


if __name__ == "__main__":
    unittest.main()
