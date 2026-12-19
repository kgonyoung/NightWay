import copy
import json
import sys
import tempfile
import unittest
from datetime import datetime, timezone
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))

from bus_route_shapes import (  # noqa: E402
    ShapeApiError,
    build_shape_cache,
    bus_step_geometry,
    load_shape_cache,
    parse_route_path_xml,
    route_path_api_status,
    route_shape_cache_status,
    fetch_route_path,
)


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


def bus_fixture():
    return {
        "fare": 2500,
        "sourceDate": "2026-11-02",
        "routes": [{
            "id": "SEOUL_ROUTE_100",
            "name": "NTEST",
            "officialRouteId": "100",
            "stops": [
                {"id": "SEOUL_STOP_1", "name": "A", "lat": 37.5, "lng": 127.0, "sequence": 1},
                {"id": "SEOUL_STOP_2", "name": "B", "lat": 37.51, "lng": 127.01, "sequence": 2},
                {"id": "SEOUL_STOP_3", "name": "C", "lat": 37.52, "lng": 127.02, "sequence": 3},
            ],
        }],
    }


def geometry_fixture():
    return [
        [127.0, 37.5],
        [127.005, 37.505],
        [127.01, 37.51],
        [127.015, 37.515],
        [127.02, 37.52],
    ]


class BusRouteShapeTest(unittest.TestCase):
    def test_parse_official_wgs84_path(self):
        payload = b"""<?xml version='1.0' encoding='UTF-8'?>
        <ServiceResult><msgHeader><headerCd>0</headerCd></msgHeader><msgBody>
          <itemList><no>2</no><gpsX>127.01</gpsX><gpsY>37.51</gpsY><posX>200</posX><posY>300</posY></itemList>
          <itemList><no>1</no><gpsX>127.00</gpsX><gpsY>37.50</gpsY><posX>100</posX><posY>200</posY></itemList>
        </msgBody></ServiceResult>"""
        parsed = parse_route_path_xml(payload, route_id="100")
        self.assertEqual(parsed["geometry"], [[127.0, 37.5], [127.01, 37.51]])

    def test_parser_rejects_pixel_or_tm_coordinates_and_bad_order(self):
        pixel = b"<root><itemList><no>1</no><gpsX>180</gpsX><gpsY>330</gpsY></itemList><itemList><no>2</no><gpsX>181</gpsX><gpsY>331</gpsY></itemList></root>"
        skipped = b"<root><itemList><no>1</no><gpsX>127</gpsX><gpsY>37.5</gpsY></itemList><itemList><no>3</no><gpsX>127.1</gpsX><gpsY>37.6</gpsY></itemList></root>"
        with self.assertRaises(ShapeApiError):
            parse_route_path_xml(pixel, route_id="100")
        with self.assertRaises(ShapeApiError):
            parse_route_path_xml(skipped, route_id="100")

    def test_build_matches_stops_monotonically_and_marks_display_only(self):
        calls = []

        def fetcher(route_id):
            calls.append(route_id)
            return {"routeId": route_id, "geometry": geometry_fixture()}

        cache = build_shape_cache(
            bus_fixture(),
            fetcher=fetcher,
            generated_at=datetime(2026, 11, 30, tzinfo=timezone.utc),
        )
        self.assertEqual(calls, ["100"])
        self.assertTrue(cache["displayOnly"])
        self.assertFalse(cache["usedForRouting"])
        anchors = cache["routes"][0]["stops"]
        self.assertEqual([anchor["geometryIndex"] for anchor in anchors], [0, 2, 4])
        step = {"mode": "버스", "routeId": "SEOUL_ROUTE_100", "from": "SEOUL_STOP_1", "to": "SEOUL_STOP_2"}
        self.assertEqual(bus_step_geometry(step, cache), [[37.5, 127.0], [37.505, 127.005], [37.51, 127.01]])

    def test_cache_must_match_current_snapshot_exactly(self):
        cache = build_shape_cache(bus_fixture(), fetcher=lambda route_id: {"geometry": geometry_fixture()})
        changed = bus_fixture()
        changed["sourceDate"] = "2026-12-01"
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "shapes.json"
            path.write_text(json.dumps(cache), encoding="utf-8")
            with self.assertRaises(ShapeApiError):
                load_shape_cache(path, changed)
            self.assertEqual(route_shape_cache_status(path, changed)["state"], "invalid")

    def test_cache_status_reports_missing_without_exposing_key(self):
        with tempfile.TemporaryDirectory() as directory:
            status = route_shape_cache_status(
                Path(directory) / "missing.json",
                bus_fixture(),
                {"SEOUL_BUS_API_KEY": "secret"},
            )
        self.assertEqual(status["state"], "missing")
        self.assertEqual(status["api"]["state"], "insecure-blocked")
        self.assertNotIn("secret", json.dumps(status))

    def test_api_requires_explicit_http_opt_in(self):
        self.assertEqual(route_path_api_status({})["state"], "key-missing")
        self.assertEqual(route_path_api_status({"SEOUL_BUS_API_KEY": "x"})["state"], "insecure-blocked")
        self.assertEqual(route_path_api_status({
            "SEOUL_BUS_API_KEY": "x",
            "NIGHTWAY_ALLOW_INSECURE_BUS_API": "1",
        })["state"], "ready")

    def test_geometry_far_from_stops_is_rejected(self):
        far = copy.deepcopy(geometry_fixture())
        for point in far:
            point[0] += 1.0
        with self.assertRaises(ShapeApiError):
            build_shape_cache(bus_fixture(), fetcher=lambda route_id: {"geometry": far})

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
        with self.assertRaises(ShapeApiError) as raised:
            fetch_route_path(
                "100", environ=values,
                opener=lambda request, timeout: FakeResponse(payload),
            )
        message = str(raised.exception)
        self.assertNotIn("abc", message)
        self.assertIn("[redacted]", message)


if __name__ == "__main__":
    unittest.main()
