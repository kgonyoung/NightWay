from pathlib import Path
import re
import sys
import tempfile
import unittest
from unittest import mock

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT / "scripts"))
import visualize
from schematic_map import draw_schematic_map


class SchematicMapTest(unittest.TestCase):
    def setUp(self):
        # A self-contained fixture: tests must not need a previously generated report.
        def step(a, b, mode, cost, time, action=""):
            points={"start":(37.5,127.0), "station":(37.51,127.01), "end":(37.52,127.02)}
            return {"from":a,"to":b,"fromName":a,"toName":b,"mode":mode,
                    "fromLat":points[a][0],"fromLng":points[a][1],
                    "toLat":points[b][0],"toLng":points[b][1],
                    "cost":cost,"time":time,"bikeAction":action}
        paths=[{"label":"추천 후보 1","totalCost":0,"totalTime":20,
                "steps":[step("start","end","도보",0,20)]},
               {"label":"추천 후보 2","totalCost":1000,"totalTime":12,
                "steps":[step("start","start","따릉이",1000,1,"대여"),
                         step("start","station","따릉이",0,5,"이동"),
                         step("station","station","따릉이",0,1,"반납"),
                         step("station","end","도보",0,5)]}]
        self.data={"paths":[],"paretoPaths":paths,"query":{"start":"start","end":"end",
                   "startName":"start","endName":"end","startLat":37.5,"startLng":127,
                   "endLat":37.52,"endLng":127.02}}

    def render(self,data=None):
        with tempfile.TemporaryDirectory() as directory:
            path=Path(directory)/"map.html"
            self.assertTrue(visualize.draw_map(data or self.data,path))
            return path.read_text(encoding="utf-8")

    def test_default_is_complete_offline_document(self):
        result=self.render()
        self.assertIn("오프라인 경로도",result)
        self.assertIn("직선으로 연결한 위치 개략도",result)
        self.assertIn("<svg",result)
        self.assertNotRegex(result,r'(?:src|href)=[\"\']https?://')
        self.assertNotIn("leaflet",result.lower())
        self.assertIn("default-src 'none'",result)

    def test_bike_actions_and_all_candidates_are_present(self):
        result=self.render()
        self.assertIn("따릉이 대여",result)
        self.assertIn("따릉이 반납",result)
        self.assertIn("━ 따릉이", result)
        self.assertNotIn("━ 택시", result)
        self.assertIn("1,000원",result)
        self.assertEqual(len(re.findall(r'data-route="\d+"',result)),2)
        self.assertIn('data-panel="1" hidden',result)

    def test_names_and_labels_cannot_inject_html(self):
        self.data["paretoPaths"][0]["label"]='<img src="https://bad.example/x">'
        self.data["paretoPaths"][0]["steps"][0]["fromName"]='<script>alert(1)</script>'
        result=self.render()
        self.assertIn("&lt;img",result)
        self.assertNotIn('<img src="https://bad',result)
        self.assertNotIn("<script>alert",result)

    def test_empty_same_location_trip_is_displayed(self):
        data={"paths":[{"label":"same", "totalCost":0,"totalTime":0,"steps":[]}],
              "query":{"start":"a","end":"a","startName":"same","endName":"same",
                       "startLat":37,"startLng":127,"endLat":37,"endLng":127}}
        result=self.render(data)
        self.assertIn("이동·대여·요금 없음",result)
        self.assertNotIn("nan",result.lower())

    def test_bad_coordinates_are_rejected(self):
        self.data["paretoPaths"][0]["steps"][0]["fromLat"]=float("nan")
        with tempfile.TemporaryDirectory() as directory, self.assertRaises(ValueError):
            draw_schematic_map(self.data,Path(directory)/"bad.html")

    def test_online_missing_geometry_draws_markers_without_straight_lines(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "online.html"
            self.assertTrue(visualize.draw_map(self.data, path, "online"))
            result = path.read_text(encoding="utf-8")
        self.assertNotIn("L.polyline(", result)
        self.assertIn("도로 경로 미확인", result)
        self.assertIn('id="nightway-road-coverage"', result)

    def test_online_draws_display_geometry_without_changing_trip_time(self):
        step = self.data["paretoPaths"][0]["steps"][0]
        step["displayGeometry"] = [[37.5, 127.0], [37.51, 127.03], [37.52, 127.02]]
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "online.html"
            self.assertTrue(visualize.draw_map(self.data, path, "online"))
            result = path.read_text(encoding="utf-8")
        self.assertIn("[37.51, 127.03]", result)
        self.assertIn("지도 표시용", result)
        self.assertEqual(step["time"], 20)

    def test_online_prefers_cached_route_geometry(self):
        step = self.data["paretoPaths"][0]["steps"][0]
        step["geometry"] = [[37.5, 127.0], [37.505, 127.02], [37.52, 127.02]]
        step["routingSource"] = "osrm:foot"
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "online.html"
            self.data["routingModel"] = {"routedEdges": 1, "strictRoadCoverage": True}
            self.assertTrue(visualize.draw_map(self.data, path, "online"))
            result = path.read_text(encoding="utf-8")
        self.assertIn("37.505", result)
        self.assertIn("검증된 캐시 경로만 탐색", result)
        self.assertIn("지도 오류 수정", result)

    def test_online_prefers_official_bus_shape_without_changing_results(self):
        step = self.data["paretoPaths"][0]["steps"][0]
        step.update({
            "mode": "버스", "routeId": "SEOUL_ROUTE_100",
            "from": "start", "to": "end",
        })
        cache = {
            "routes": [{
                "routeId": "SEOUL_ROUTE_100",
                "geometry": [[127.0, 37.5], [127.03, 37.515], [127.02, 37.52]],
                "stops": [
                    {"stopId": "start", "geometryIndex": 0},
                    {"stopId": "end", "geometryIndex": 2},
                ],
            }],
        }
        original_time = step["time"]
        with tempfile.TemporaryDirectory() as directory, \
                mock.patch.object(visualize, "load_bus_shape_cache_for_map", return_value=cache):
            path = Path(directory) / "online.html"
            self.assertTrue(visualize.draw_map(self.data, path, "online"))
            result = path.read_text(encoding="utf-8")
        self.assertIn("127.03", result)
        self.assertIn("서울시 공식 노선경로 형상", result)
        self.assertIn("추천 순위에 미반영", result)
        self.assertEqual(step["time"], original_time)

    def test_online_map_uses_real_basemap_and_fits_route_extent(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "online.html"
            self.assertTrue(visualize.draw_map(self.data, path, "online"))
            result = path.read_text(encoding="utf-8")

        self.assertIn("https://tiles.osm.kr/hot/{z}/{x}/{y}.png", result)
        self.assertIn("s2cloudless-2024_3857", result)
        self.assertIn("osm_3857", result)
        self.assertIn("Copernicus Sentinel data 2024", result)
        self.assertIn("fitBounds", result)
        self.assertIn("버스는 공식 노선 형상이 있는 구간", result)
        self.assertIn(".get('candidate')", result)
        self.assertIn("nightway:candidate", result)
        self.assertIn('id="nightway-candidate"', result)


if __name__ == "__main__":
    unittest.main()
