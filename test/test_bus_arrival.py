import sys
import unittest
from datetime import datetime, timezone
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))

import bus_arrival  # noqa: E402


class FakeResponse:
    def __init__(self, payload):
        self.payload = payload
        self.headers = {}

    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False

    def read(self, limit):
        return self.payload


SUCCESS_XML = b"""<?xml version="1.0" encoding="UTF-8"?>
<ServiceResult>
  <msgHeader><headerCd>0</headerCd><headerMsg>normal service</headerMsg></msgHeader>
  <msgBody><itemList>
    <stNm>Hongdae</stNm><rtNm>N51</rtNm><mkTm>2026-11-30 01:02:03.0</mkTm>
    <arrmsg1>3 stops away</arrmsg1><traTime1>420</traTime1><reride_Num1>3</reride_Num1>
    <vehId1>123456789</vehId1><plainNo1>Seoul 70 A 1234</plainNo1><isLast1>0</isLast1><isArrive1>0</isArrive1>
    <arrmsg2>15 minutes</arrmsg2><traTime2>900</traTime2><reride_Num2>8</reride_Num2>
    <vehId2>987654321</vehId2><isLast2>1</isLast2><isArrive2>0</isArrive2>
  </itemList></msgBody>
</ServiceResult>"""


class BusArrivalTest(unittest.TestCase):
    def test_parses_two_arrivals_into_small_stable_schema(self):
        data = bus_arrival.parse_arrival_xml(
            SUCCESS_XML,
            stop_id="111000001",
            route_id="100100593",
            sequence=7,
            queried_at=datetime(2026, 11, 30, tzinfo=timezone.utc),
        )
        self.assertEqual((data["routeName"], data["stopName"]), ("N51", "Hongdae"))
        self.assertEqual(len(data["arrivals"]), 2)
        self.assertEqual(data["arrivals"][0]["estimatedSeconds"], 420)
        self.assertTrue(data["arrivals"][1]["lastBus"])
        self.assertTrue(data["advisoryOnly"])
        self.assertFalse(data["usedForRouting"])

    def test_provider_errors_and_malformed_fields_fail_closed(self):
        error_xml = b"<ServiceResult><msgHeader><headerCd>4</headerCd><headerMsg>bad key</headerMsg></msgHeader></ServiceResult>"
        with self.assertRaisesRegex(bus_arrival.ArrivalApiError, "\(4\)"):
            bus_arrival.parse_arrival_xml(error_xml, stop_id="1", route_id="2", sequence=1)
        bad_time = SUCCESS_XML.replace(b"<traTime1>420</traTime1>", b"<traTime1>-1</traTime1>")
        with self.assertRaisesRegex(bus_arrival.ArrivalApiError, "traTime1"):
            bus_arrival.parse_arrival_xml(bad_time, stop_id="1", route_id="2", sequence=1)

    def test_configuration_requires_key_and_explicit_http_consent(self):
        self.assertEqual(bus_arrival.arrival_api_status({})["state"], "key-missing")
        self.assertEqual(
            bus_arrival.arrival_api_status({"SEOUL_BUS_API_KEY": "secret"})["state"],
            "insecure-blocked",
        )
        ready = bus_arrival.arrival_api_status({
            "SEOUL_BUS_API_KEY": "secret",
            "NIGHTWAY_ALLOW_INSECURE_BUS_API": "1",
        })
        self.assertEqual(ready["state"], "ready")

    def test_invalid_identifiers_fail_before_network(self):
        values = {"SEOUL_BUS_API_KEY": "secret", "NIGHTWAY_ALLOW_INSECURE_BUS_API": "1"}
        for stop_id, route_id, sequence in (("bad", "2", 1), ("1", "bad", 1), ("1", "2", 0)):
            with self.subTest(stop_id=stop_id, route_id=route_id, sequence=sequence):
                with self.assertRaises(bus_arrival.ArrivalApiError):
                    bus_arrival.fetch_arrivals(stop_id, route_id, sequence, environ=values)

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
        with self.assertRaises(bus_arrival.ArrivalApiError) as raised:
            bus_arrival.fetch_arrivals(
                "1", "2", 1, environ=values,
                opener=lambda request, timeout: FakeResponse(payload),
            )
        message = str(raised.exception)
        self.assertNotIn("abc", message)
        self.assertIn("[redacted]", message)


if __name__ == "__main__":
    unittest.main()
