"""End-to-end Flask to C++ checks for the official-only runtime."""
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
import web_app  # noqa: E402


@unittest.skipUnless(os.environ.get("NIGHTWAY_RUN_INTEGRATION") == "1", "requires freshly built C++ binary")
class RouteIntegrationTest(unittest.TestCase):
    START = "SEOUL_STOP_113000414"  # 홍대입구역
    END = "SEOUL_STOP_101000028"    # 숭례문.서울역4번출구

    def setUp(self):
        web_app.app.config.update(TESTING=True)
        self.client = web_app.app.test_client()

    def route(self, start=None, end=None, budget=40000, max_walk=30, multimodal=False, allow_bike=True):
        response = self.client.post("/api/route", json={
            "start": start or self.START,
            "end": end or self.END,
            "budget": budget,
            "maxWalk": max_walk,
            "multimodal": multimodal,
            "allowBike": allow_bike,
        })
        self.assertEqual(response.status_code, 200, response.get_json())
        return response.get_json()

    def test_hongdae_to_seoul_station_uses_official_n51(self):
        payload = self.route()
        data = payload["data"]
        self.assertEqual(data["query"]["startName"], "홍대입구역")
        self.assertEqual(data["query"]["endName"], "숭례문.서울역4번출구")
        self.assertTrue(data["paths"])
        bus_steps = [step for step in data["paths"][0]["steps"] if step["mode"] == "버스"]
        self.assertTrue(bus_steps)
        self.assertEqual({step["routeId"] for step in bus_steps}, {"SEOUL_ROUTE_117000002"})
        self.assertEqual(data["paths"][0]["totalCost"], 2500)
        self.assertEqual([service["routeName"] for service in data["officialServiceWindows"]["services"]], ["N51"])
        self.assertFalse(data["dataModel"]["prototype"])
        self.assertEqual(data["dataModel"]["syntheticServices"], [])
        self.assertNotIn("bikeModel", data)
        self.assertNotIn("timeModel", data)

    def test_below_official_bus_fare_has_no_path(self):
        data = self.route(budget=2499)["data"]
        self.assertEqual(data["paths"], [])
        self.assertEqual(data["paretoPaths"], [])

    def test_multimodal_comparison_applies_budget_and_retains_detailed_routes(self):
        start, end = "SEOUL_STOP_104000137", self.START
        result = self.route(start=start, end=end, budget=50000, max_walk=500, multimodal=True)
        data = result["data"]
        self.assertEqual(data["mobilityComparison"]["taxiBasis"], "road")
        self.assertEqual(data["mobilityComparison"]["bikeBasis"], "road")
        taxi = next(path for path in data["paretoPaths"] if path["steps"][0]["mode"] == "택시")
        self.assertEqual((taxi["totalCost"], taxi["totalTime"], taxi["totalWalkTime"]), (20700, 18, 0))
        self.assertTrue(taxi["steps"][0]["geometry"])
        bike = next(path for path in data["paretoPaths"] if path["bikeRentals"])
        bike_steps = [step for step in bike["steps"] if step["mode"] == "따릉이"]
        self.assertEqual([step["bikeAction"] for step in bike_steps], ["대여", "이동", "반납"])
        self.assertEqual([step["cost"] for step in bike_steps], [2000, 0, 0])
        self.assertEqual(bike["totalCost"], 2000)
        self.assertEqual(bike_steps[1]["time"], 62)
        self.assertTrue(bike_steps[1]["geometry"])
        self.assertFalse((web_app.ROUTES_DIR / result["routeId"] / web_app.TRIP_CACHE_FILENAME).exists())
        below_ticket = self.route(start=start, end=end, budget=1999, multimodal=True)["data"]
        self.assertFalse(any(path["bikeRentals"] for path in below_ticket["paretoPaths"]))
        self.assertEqual(below_ticket["budgetAnalysis"]["minimumRequiredCost"], 2000)
        low = self.route(start=start, end=end, budget=2000, multimodal=True)["data"]
        self.assertTrue(any(path["bikeRentals"] for path in low["paretoPaths"]))
        self.assertFalse(any(step["mode"] == "택시" for path in low["paretoPaths"] for step in path["steps"]))

    def test_multimodal_trip_without_cached_roads_keeps_estimates(self):
        data = self.route(budget=50000, multimodal=True)["data"]
        self.assertEqual(data["mobilityComparison"], {"taxiBasis": "estimate", "bikeBasis": "estimate"})
        self.assertNotIn("extendedRentalFare", data["bikeModel"])

    def test_goyang_place_is_a_routable_origin_and_destination(self):
        office = "GOYANG_PLACE_ILSANDONG_OFFICE"
        outbound = self.route(start=self.START, end=office, budget=50000, multimodal=True)["data"]
        self.assertEqual(outbound["query"]["endName"], "일산동구청")
        taxi = next(path for path in outbound["paretoPaths"] if len(path["steps"]) == 1)
        self.assertEqual((taxi["totalCost"], taxi["totalTime"]), (27980, 22))
        self.assertEqual(taxi["steps"][0]["routingSource"], "osrm:driving")

        konkuk = self.route(start="SEOUL_STOP_104000136", end=office, budget=50000, multimodal=True)["data"]
        taxi = next(path for path in konkuk["paretoPaths"] if len(path["steps"]) == 1)
        self.assertEqual((taxi["totalCost"], taxi["totalTime"]), (45620, 38))
        self.assertGreater(len(taxi["steps"][0]["geometry"]), 100)

        inbound = self.route(start=office, end=self.START, budget=50000, multimodal=True)["data"]
        self.assertEqual(inbound["query"]["startName"], "일산동구청")
        self.assertEqual(inbound["mobilityComparison"]["taxiBasis"], "estimate")
        taxi = inbound["paretoPaths"][0]
        expected = 6240 + int((taxi["steps"][0]["distance"] * 1000 - 1600) // 131) * 130
        self.assertEqual(taxi["totalCost"], expected)

        local = self.route(start=office, end="GOYANG_PLACE_JEONGBALSAN", budget=0)["data"]
        self.assertEqual(local["paretoPaths"][0]["steps"][0]["mode"], "도보")

    def test_budget_can_cover_a_bus_to_taxi_transfer_to_ilsan(self):
        data = self.route(start="SEOUL_STOP_104000136", end="GOYANG_PLACE_ILSANDONG_OFFICE",
                          budget=30000, max_walk=30, multimodal=True, allow_bike=False)["data"]
        self.assertTrue(data["budgetAnalysis"]["affordable"])
        for path in data["paretoPaths"]:
            self.assertLessEqual(path["totalCost"], 30000)
            self.assertLessEqual(path["totalWalkTime"], 30)
        mixed = next(path for path in data["paretoPaths"]
                     if {"버스", "택시"}.issubset(step["mode"] for step in path["steps"]))
        taxi = next(step for step in mixed["steps"] if step["mode"] == "택시")
        self.assertIn(taxi["from"], ("SEOUL_STOP_114000028", "SEOUL_STOP_115000320"))
        self.assertEqual(taxi["routingSource"], "osrm:driving")
        self.assertGreater(len(taxi["geometry"]), 100)
        with_bike = self.route(start="SEOUL_STOP_104000136", end="GOYANG_PLACE_ILSANDONG_OFFICE",
                               budget=30000, max_walk=30, multimodal=True)["data"]
        self.assertTrue(any({"따릉이", "택시"}.issubset(step["mode"] for step in path["steps"])
                            for path in with_bike["paretoPaths"]))

    def test_same_official_stop_is_zero_cost_empty_trip(self):
        data = self.route(start=self.START, end=self.START, budget=0, max_walk=0)["data"]
        self.assertEqual(data["paretoPaths"][0]["totalCost"], 0)
        self.assertEqual(data["paretoPaths"][0]["steps"], [])

    def test_synthetic_departure_request_is_rejected(self):
        response = self.client.post("/api/route", json={
            "start": self.START, "end": self.END, "budget": 40000,
            "maxWalk": 30, "departureTime": "23:50",
        })
        self.assertEqual(response.status_code, 400)
        self.assertIn("가상 운행표 기능은 제거", response.get_json()["error"])

    def test_saved_official_route_can_generate_offline_map(self):
        payload = self.route()
        response = self.client.post("/api/visualize", json={
            "routeId": payload["routeId"],
        })
        self.assertEqual(response.status_code, 200, response.get_json())
        self.assertEqual(response.get_json()["mapStyle"], "schematic")
        map_url = response.get_json()["mapUrl"]
        with self.client.get(map_url) as schematic:
            self.assertEqual(schematic.headers["Referrer-Policy"], "no-referrer")
            self.assertNotIn("tile.openstreetmap.org", schematic.get_data(as_text=True))

        with patch.dict(os.environ, {"NIGHTWAY_OSRM_FOOT_URL": ""}):
            online = self.client.post("/api/visualize", json={
                "routeId": payload["routeId"], "mapStyle": "online",
            })
        self.assertEqual(online.status_code, 200, online.get_json())
        self.assertNotEqual(online.get_json()["mapUrl"], map_url)
        with self.client.get(online.get_json()["mapUrl"]) as rendered:
            self.assertEqual(rendered.headers["Referrer-Policy"], "no-referrer")
            source = rendered.get_data(as_text=True)
            self.assertIn("https://tiles.osm.kr/hot/{z}/{x}/{y}.png", source)
            self.assertIn("https://tiles.maps.eox.at/wmts?layer=s2cloudless-2024_3857", source)
            self.assertIn("https://tiles.maps.eox.at/wmts?layer=osm_3857", source)
            self.assertIn("nightway:tile-error", source)

    def test_home_walk_is_part_of_search_limits_and_saved_map(self):
        with tempfile.TemporaryDirectory(prefix="home-route-test-", dir=ROOT / "output") as directory:
            root = Path(directory)
            bus_file = root / "official.json"
            bus_file.write_text(json.dumps({
                "schemaVersion": 2,
                "model": "official-route-stops",
                "sourceDate": "2026-11-02",
                "fare": 2500,
                "routes": [{"id": "SEOUL_ROUTE_TEST", "name": "N-test", "stops": [
                    {"id": "SEOUL_STOP_A", "name": "A", "lat": 37.500, "lng": 127.0},
                    {"id": "SEOUL_STOP_B", "name": "B", "lat": 37.510, "lng": 127.0},
                ]}],
            }), encoding="utf-8")
            query = {"start": "SEOUL_STOP_A", "home": {"lat": 37.5109, "lng": 127.0}, "budget": 2500}
            with patch.dict(os.environ, {"NIGHTWAY_BUS_DATA": bus_file.relative_to(ROOT).as_posix()}), \
                    patch.object(web_app, "ROUTES_DIR", root / "routes"), \
                    patch.object(web_app, "OUTPUT_DIR", root):
                too_short = self.client.post("/api/route", json={**query, "maxWalk": 1})
                self.assertEqual(too_short.status_code, 200, too_short.get_json())
                self.assertEqual(too_short.get_json()["data"]["paths"], [])

                response = self.client.post("/api/route", json={**query, "maxWalk": 2})
                self.assertEqual(response.status_code, 200, response.get_json())
                payload = response.get_json()
                data = payload["data"]
                self.assertEqual(data["query"]["end"], web_app.HOME_NODE_ID)
                self.assertEqual(data["query"]["endLat"], query["home"]["lat"])
                self.assertEqual(data["query"]["endLng"], query["home"]["lng"])
                path = data["paretoPaths"][0]
                self.assertEqual(path["totalWalkTime"], 2)
                self.assertEqual(path["totalTime"], path["steps"][0]["time"] + 2)
                self.assertEqual([step["mode"] for step in path["steps"]], ["버스", "도보"])
                self.assertEqual(path["steps"][-1]["toName"], "집")

                route_id = payload["routeId"]
                saved = self.client.get(f"/api/routes/{route_id}")
                self.assertEqual(saved.get_json()["data"]["query"], data["query"])
                response = self.client.post("/api/visualize", json={"routeId": route_id})
                self.assertEqual(response.status_code, 200, response.get_json())
                self.assertEqual(response.get_json()["mapStyle"], "schematic")
                with self.client.get(response.get_json()["mapUrl"] + "?candidate=0") as rendered:
                    self.assertEqual(rendered.status_code, 200)
                    self.assertEqual(rendered.headers["X-Frame-Options"], "SAMEORIGIN")
                    self.assertEqual(rendered.headers["Content-Security-Policy"], "frame-ancestors 'self'")
                    self.assertIn("━ 버스", rendered.get_data(as_text=True))
                    self.assertNotIn("━ 따릉이", rendered.get_data(as_text=True))
                with self.client.get(f"/output/routes/{route_id}/results.json") as results:
                    self.assertEqual(results.headers["X-Frame-Options"], "DENY")


if __name__ == "__main__":
    unittest.main()
