"""Check map fare labels without external road requests."""
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
import visualize  # noqa: E402


class FareMapTest(unittest.TestCase):
    @staticmethod
    def data(route="N13"):
        steps = []
        for index, (cost, boarding) in enumerate(((2150, True), (0, False))):
            steps.append({
                "from": str(index), "fromName": str(index), "fromLat": 37.5, "fromLng": 127.0 + index * .01,
                "to": str(index + 1), "toName": str(index + 1), "toLat": 37.5, "toLng": 127.01 + index * .01,
                "mode": "버스", "cost": cost, "time": 3, "routeId": route, "busBoarding": boarding,
            })
        return {"paths": [{"label": "route", "algo": "dijkstra", "steps": steps}]}

    def render(self, data):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "map.html"
            self.assertTrue(visualize.draw_map(data, path))
            return path.read_text(encoding="utf-8")

    def test_map_shows_route_and_boarding_state(self):
        result = self.render(self.data())
        self.assertIn("N13", result)
        self.assertIn("새 탑승", result)
        self.assertIn("계속 탑승", result)
        self.assertIn("2,150원", result)

    def test_map_marks_demo_service_and_accepts_legacy_steps(self):
        result = self.render(self.data("DEMO_GWANGJIN_SINCHON"))
        self.assertIn("시연 연결", result)
        self.assertNotIn("DEMO_GWANGJIN_SINCHON", result)
        data = self.data()
        for step in data["paths"][0]["steps"]:
            del step["routeId"]
            del step["busBoarding"]
        result = self.render(data)
        self.assertNotIn("계속 탑승", result)

    def test_rental_and_return_markers_do_not_request_road(self):
        data = self.data()
        for step, action in zip(data["paths"][0]["steps"], ("대여", "반납")):
            step.update(mode="따릉이", bikeAction=action, toLat=step["fromLat"], toLng=step["fromLng"])
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "map.html"
            self.assertTrue(visualize.draw_map(data, path, "online"))
            result = path.read_text(encoding="utf-8")
            self.assertNotIn("L.polyline(", result)
            self.assertIn("따릉이 대여", result)
            self.assertIn("따릉이 반납", result)


if __name__ == "__main__":
    unittest.main()
