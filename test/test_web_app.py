import json
import os
import subprocess
import sys
import tempfile
import unittest
from datetime import date
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
import web_app  # noqa: E402


class WebAppApiTest(unittest.TestCase):
    def setUp(self):
        web_app.clear_arrival_cache()
        self.backend_patch = mock.patch.dict(os.environ, {"NIGHTWAY_BACKEND": "auto"})
        self.backend_patch.start()
        self.temp_dir = tempfile.TemporaryDirectory()
        self.routes_dir = Path(self.temp_dir.name) / "routes"
        self.archive_dir = Path(self.temp_dir.name) / "routes_archive"
        self.routes_patch = mock.patch.object(web_app, "ROUTES_DIR", self.routes_dir)
        self.archive_patch = mock.patch.object(web_app, "ROUTES_ARCHIVE_DIR", self.archive_dir)
        self.nodes_patch = mock.patch.object(web_app, "load_nodes", return_value=[
            {"id": "start", "name": "출발", "type": "심야버스", "routes": ["N51"]},
            {"id": "end", "name": "도착", "type": "심야버스", "routes": ["N51"]},
        ])
        self.routes_patch.start()
        self.archive_patch.start()
        self.nodes_patch.start()
        web_app.app.config.update(TESTING=True)
        self.client = web_app.app.test_client()

    def tearDown(self):
        self.nodes_patch.stop()
        self.archive_patch.stop()
        self.routes_patch.stop()
        self.backend_patch.stop()
        self.temp_dir.cleanup()

    @staticmethod
    def request_body(**changes):
        body = {"start": "start", "end": "end", "budget": 40000, "maxWalk": 30}
        body.update(changes)
        return body

    @staticmethod
    def fake_nightway():
        def run(start, end, budget, max_walk, output_path):
            path = Path(output_path)
            if not path.is_absolute():
                path = ROOT / path
            path.parent.mkdir(parents=True, exist_ok=True)
            result = {
                "sourceSnapshot": web_app.bus_snapshot_identity(),
                "query": {"start": start, "startName": "출발", "startLat": 37.5, "startLng": 127.0,
                          "end": end, "endName": "도착", "endLat": 37.6, "endLng": 127.1,
                          "budget": budget, "maxWalkTime": max_walk},
                "paths": [{"algo": "dijkstra", "label": "테스트 경로", "steps": [
                    {"from": start, "to": end, "fromName": "출발", "toName": "도착",
                     "fromLat": 37.5, "fromLng": 127.0, "toLat": 37.6, "toLng": 127.1,
                     "mode": "도보", "cost": 0, "time": 0, "distance": 0}],
                    "totalCost": 0, "totalTime": 0, "totalDistance": 0,
                    "visitedCount": 1, "elapsedUs": 1}],
            }
            path.write_text(json.dumps(result, ensure_ascii=False), encoding="utf-8")
            return subprocess.CompletedProcess([], 0, stdout="ok", stderr="")
        return run

    def test_home_is_official_only(self):
        page = self.client.get("/").get_data(as_text=True)
        self.assertIn("서울 심야버스 경로 비교", page)
        self.assertIn("공식 데이터 상태", page)
        for removed in ("발표 시연 프리셋", "presentationBtn", "scheduleDemo", "departureTime", "refreshBikeBtn"):
            self.assertNotIn(removed, page)

    def test_kakao_javascript_key_is_only_inserted_into_served_map_documents(self):
        route_id = "a" * 32
        map_file = self.routes_dir / route_id / "map_kakao.html"
        map_file.parent.mkdir(parents=True)
        map_file.write_text(web_app.render_kakao_map(), encoding="utf-8")
        url = f"/output/routes/{route_id}/map_kakao.html"
        key = "test-map-key"
        with mock.patch.dict(os.environ, {"NIGHTWAY_KAKAO_MAP_JS_KEY": ""}):
            self.assertNotIn('value="kakao"', self.client.get("/").get_data(as_text=True))
            self.assertEqual(self.client.post("/api/visualize", json={"routeId": route_id, "mapStyle": "kakao"}).status_code, 503)
            self.assertEqual(self.client.get(url).status_code, 404)

        with mock.patch.dict(os.environ, {"NIGHTWAY_KAKAO_MAP_JS_KEY": key}):
            page = self.client.get("/")
            self.assertIn('value="kakao" selected', page.get_data(as_text=True))
            self.assertNotIn(key, page.get_data(as_text=True))
            self.assertEqual(page.headers["Referrer-Policy"], "no-referrer")
            for map_url in (url, "/map/overview?provider=kakao"):
                response = self.client.get(map_url)
                self.assertEqual(response.status_code, 200)
                self.assertIn(f"appkey={key}&amp;autoload=false", response.get_data(as_text=True))
                self.assertEqual(response.headers["Referrer-Policy"], "origin")
                self.assertEqual(response.headers["X-Frame-Options"], "SAMEORIGIN")
            self.assertNotIn(key, map_file.read_text(encoding="utf-8"))

    def test_real_official_status_and_hongdae_search(self):
        self.nodes_patch.stop()
        try:
            status = self.client.get("/api/data/status")
            hongdae = self.client.get("/api/nodes?q=홍대").get_json()
            directory = self.client.get("/stops").get_data(as_text=True)
            hongdae_directory = self.client.get("/stops?q=홍대입구역").get_data(as_text=True)
            ilsan_directory = self.client.get("/stops?q=일산 동구청").get_data(as_text=True)
            ilsan = self.client.get("/api/nodes?q=일산").get_json()
        finally:
            self.nodes_patch.start()
        self.assertEqual(status.status_code, 200)
        bus = status.get_json()["data"]["bus"]
        backend = status.get_json()["data"]["backend"]
        self.assertEqual((bus["model"], bus["routes"], bus["stops"]), ("official-route-stops", 14, 2100))
        self.assertIn(backend["state"], {"ready", "missing-runtime", "missing-binary", "invalid-config"})
        self.assertIsInstance(bus["sourceAgeDays"], int)
        self.assertIn(bus["liveArrivals"]["state"], {"key-missing", "insecure-blocked", "ready"})
        self.assertIn(bus["routeShapes"]["state"], {"missing", "invalid", "ready"})
        self.assertTrue(any("홍대입구역" in node["name"] for node in hongdae))
        self.assertTrue(all(node["type"] == "심야버스" for node in hongdae))
        self.assertIn("1,483곳", directory)
        self.assertIn("홍대입구역", hongdae_directory)
        self.assertIn("113000414", hongdae_directory)
        self.assertIn("검색 결과 1곳", ilsan_directory)
        self.assertIn("일산동구청", ilsan_directory)
        self.assertEqual(len(ilsan), 8)
        self.assertTrue(all(node["type"] == "장소" for node in ilsan))

    def test_health_endpoint_uses_only_core_readiness_and_exposes_no_credentials(self):
        ready_status = {
            "generatedAt": "2026-11-30T00:00:00+00:00",
            "backend": {"state": "ready", "kind": "wsl", "executable": "build/nightway"},
            "bus": {
                "routes": 14, "stops": 2100, "sourceDate": "2026-11-02", "sourceAgeDays": 28,
                "serviceWindows": {"state": "ready"},
                "routeShapes": {"state": "missing"},
                "liveArrivals": {"state": "key-missing", "serviceKey": "must-not-leak"},
            },
        }
        with mock.patch.object(web_app, "data_status", return_value=ready_status):
            response = self.client.get("/api/health")
        self.assertEqual(response.status_code, 200)
        self.assertTrue(response.get_json()["ok"])
        self.assertEqual(response.get_json()["checks"]["optional"]["routeShapes"], "missing")
        self.assertNotIn("serviceKey", response.get_data(as_text=True))
        self.assertNotIn("executable", response.get_data(as_text=True))

        unavailable = dict(ready_status)
        unavailable["backend"] = {"state": "missing-runtime", "kind": "wsl"}
        with mock.patch.object(web_app, "data_status", return_value=unavailable):
            response = self.client.get("/api/health")
        self.assertEqual(response.status_code, 503)
        self.assertFalse(response.get_json()["ok"])

    def test_removed_demo_and_bike_endpoints_are_not_exposed(self):
        self.assertEqual(self.client.get("/api/demo/road").status_code, 404)
        self.assertEqual(self.client.post("/api/data/bikes/refresh", json={}).status_code, 404)

    def test_departure_time_is_explicitly_rejected(self):
        with mock.patch.object(web_app, "run_nightway") as run:
            response = self.client.post("/api/route", json=self.request_body(departureTime="23:50"))
        self.assertEqual(response.status_code, 400)
        self.assertIn("가상 운행표 기능은 제거", response.get_json()["error"])
        run.assert_not_called()

    def test_route_requests_get_distinct_saved_artifacts(self):
        with mock.patch.object(web_app, "run_nightway", side_effect=self.fake_nightway()):
            first = self.client.post("/api/route", json=self.request_body())
            second = self.client.post("/api/route", json=self.request_body())
        self.assertEqual((first.status_code, second.status_code), (200, 200))
        ids = [first.get_json()["routeId"], second.get_json()["routeId"]]
        self.assertNotEqual(*ids)
        self.assertTrue(all((self.routes_dir / route_id / "results.json").is_file() for route_id in ids))
        self.assertFalse(any(path.name.startswith(".pending-") for path in self.routes_dir.iterdir()))

    def test_saved_route_can_be_reopened(self):
        with mock.patch.object(web_app, "run_nightway", side_effect=self.fake_nightway()):
            created = self.client.post("/api/route", json=self.request_body()).get_json()
        reopened = self.client.get(f"/api/routes/{created['routeId']}")
        self.assertEqual(reopened.status_code, 200)
        self.assertEqual(reopened.get_json()["routeId"], created["routeId"])
        status = reopened.get_json()["data"]["liveArrivalStatus"]
        self.assertIn(status["state"], {"key-missing", "insecure-blocked", "ready"})
        self.assertEqual(reopened.get_json()["data"]["snapshotCompatibility"]["state"], "current")
        self.assertNotIn("serviceKey", reopened.get_data(as_text=True))

    def test_stale_saved_snapshot_is_rejected_and_failed_new_result_is_not_published(self):
        runner = self.fake_nightway()

        def stale_runner(*args):
            result = runner(*args)
            path = Path(args[-1])
            if not path.is_absolute():
                path = ROOT / path
            payload = json.loads(path.read_text(encoding="utf-8"))
            payload["sourceSnapshot"]["fingerprint"] = "0" * 16
            path.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
            return result

        with mock.patch.object(web_app, "run_nightway", side_effect=stale_runner):
            response = self.client.post("/api/route", json=self.request_body())
        self.assertEqual(response.status_code, 500)
        self.assertEqual(list(self.routes_dir.iterdir()), [])

        with mock.patch.object(web_app, "run_nightway", side_effect=runner):
            created = self.client.post("/api/route", json=self.request_body()).get_json()
        result_path = self.routes_dir / created["routeId"] / "results.json"
        payload = json.loads(result_path.read_text(encoding="utf-8"))
        payload["sourceSnapshot"]["fingerprint"] = "0" * 16
        result_path.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
        reopened = self.client.get(f"/api/routes/{created['routeId']}")
        self.assertEqual(reopened.status_code, 409)
        self.assertIn("다시 탐색", reopened.get_json()["error"])

    def test_archived_route_returns_gone_instead_of_ambiguous_not_found(self):
        with mock.patch.object(web_app, "run_nightway", side_effect=self.fake_nightway()):
            created = self.client.post("/api/route", json=self.request_body()).get_json()
        self.archive_dir.mkdir()
        (self.routes_dir / created["routeId"]).replace(self.archive_dir / created["routeId"])

        archived = self.client.get(f"/api/routes/{created['routeId']}")
        self.assertEqual(archived.status_code, 410)
        self.assertIn("보관소", archived.get_json()["error"])

    def test_bad_payloads_and_limits_fail_before_execution(self):
        responses = [
            self.client.post("/api/route", json=[]),
            self.client.post("/api/route", data="{", content_type="application/json"),
            self.client.post("/api/route", json=self.request_body(budget=-1)),
            self.client.post("/api/route", json=self.request_body(maxWalk=True)),
            self.client.post("/api/route", json=self.request_body(start="missing")),
        ]
        self.assertTrue(all(response.status_code == 400 and response.is_json for response in responses))

    def test_oversized_request_is_json_and_security_headers_are_present(self):
        response = self.client.post(
            "/api/route",
            data=b"{" + b" " * web_app.MAX_API_BODY_BYTES,
            content_type="application/json",
        )
        self.assertEqual(response.status_code, 413)
        self.assertTrue(response.is_json)
        self.assertIn("64KB", response.get_json()["error"])
        self.assertEqual(response.headers["X-Content-Type-Options"], "nosniff")
        self.assertEqual(response.headers["X-Frame-Options"], "DENY")
        self.assertEqual(response.headers["Referrer-Policy"], "no-referrer")
        self.assertIn("geolocation=()", response.headers["Permissions-Policy"])

    def test_route_timeout_is_json_504(self):
        with mock.patch.object(web_app, "run_nightway", side_effect=subprocess.TimeoutExpired("nightway", 30)):
            response = self.client.post("/api/route", json=self.request_body())
        self.assertEqual(response.status_code, 504)
        self.assertEqual(list(self.routes_dir.iterdir()), [])

    def test_failed_partial_result_is_not_published_or_left_pending(self):
        def fail_with_partial(start, end, budget, max_walk, output_path):
            path = Path(output_path)
            if not path.is_absolute():
                path = ROOT / path
            path.write_text("{", encoding="utf-8")
            return subprocess.CompletedProcess([], 1, stdout="", stderr="failed")

        with mock.patch.object(web_app, "run_nightway", side_effect=fail_with_partial):
            response = self.client.post("/api/route", json=self.request_body())
        self.assertEqual(response.status_code, 500)
        self.assertEqual(list(self.routes_dir.iterdir()), [])

    def test_service_windows_are_advisory_official_records(self):
        response = self.client.get("/api/data/service-windows")
        self.assertEqual(response.status_code, 200)
        data = response.get_json()["data"]
        self.assertTrue(data["advisoryOnly"])
        self.assertFalse(data["exactDepartures"])
        self.assertEqual(len(data["services"]), 14)

    def test_arrival_lookup_resolves_official_ids_and_keeps_key_server_side(self):
        nodes = [{
            "id": "SEOUL_STOP_113000414",
            "name": "홍대입구역",
            "officialStopId": "113000414",
            "type": "심야버스",
            "routes": ["N51"],
            "services": [{
                "routeName": "N51",
                "officialRouteId": "100100593",
                "sequence": 67,
            }],
        }]
        fetched = {
            "model": "seoul-bus-arrival-v1",
            "arrivals": [],
            "advisoryOnly": True,
            "usedForRouting": False,
        }
        with mock.patch.object(web_app, "load_nodes", return_value=nodes), \
             mock.patch.object(web_app, "arrival_api_status", return_value={"state": "ready"}), \
             mock.patch.object(web_app, "fetch_arrivals", return_value=fetched) as fetch:
            response = self.client.get(
                "/api/data/arrivals?node=SEOUL_STOP_113000414&route=N51"
            )
        self.assertEqual(response.status_code, 200)
        fetch.assert_called_once_with("113000414", "100100593", 67)
        data = response.get_json()["data"]
        self.assertEqual(data["requestedStopName"], "홍대입구역")
        self.assertFalse(data["cacheHit"])
        self.assertEqual(data["cacheTtlSeconds"], 20)
        self.assertNotIn("serviceKey", response.get_data(as_text=True))

    def test_arrival_lookup_reuses_short_server_cache(self):
        fetched = {"arrivals": [], "advisoryOnly": True, "usedForRouting": False}
        with mock.patch.object(web_app, "fetch_arrivals", return_value=fetched) as fetch, \
             mock.patch.object(web_app.time, "monotonic", side_effect=[100.0, 100.2, 101.0]):
            first = web_app.cached_arrivals("111000001", "100100593", 1)
            second = web_app.cached_arrivals("111000001", "100100593", 1)
        fetch.assert_called_once_with("111000001", "100100593", 1)
        self.assertFalse(first["cacheHit"])
        self.assertTrue(second["cacheHit"])
        self.assertEqual(second["cacheAgeSeconds"], 0.8)

    def test_arrival_lookup_rejects_unknown_target_and_missing_key(self):
        self.assertEqual(self.client.get("/api/data/arrivals").status_code, 400)
        nodes = [{
            "id": "stop", "name": "정류소", "officialStopId": "111000001",
            "services": [{"routeName": "N51", "officialRouteId": "100100593", "sequence": 1}],
        }]
        with mock.patch.object(web_app, "load_nodes", return_value=nodes), \
             mock.patch.dict(os.environ, {}, clear=True):
            missing = self.client.get("/api/data/arrivals?node=stop&route=N51")
            unknown = self.client.get("/api/data/arrivals?node=stop&route=N13")
        self.assertEqual(missing.status_code, 503)
        self.assertIn("SEOUL_BUS_API_KEY", missing.get_json()["error"])
        self.assertEqual(unknown.status_code, 400)

    def test_arrival_error_response_redacts_reflected_api_key(self):
        key = "abc+123%2F%3D"
        nodes = [{
            "id": "stop", "name": "정류소", "officialStopId": "111000001",
            "services": [{"routeName": "N51", "officialRouteId": "100100593", "sequence": 1}],
        }]
        unsafe = web_app.ArrivalApiError(
            "provider: abc+123/= serviceKey=abc%2B123%252F%253D"
        )
        with mock.patch.object(web_app, "load_nodes", return_value=nodes), \
             mock.patch.object(web_app, "cached_arrivals", side_effect=unsafe), \
             mock.patch.dict(os.environ, {
                 "SEOUL_BUS_API_KEY": key,
                 "NIGHTWAY_ALLOW_INSECURE_BUS_API": "1",
             }, clear=True):
            response = self.client.get("/api/data/arrivals?node=stop&route=N51")
        body = response.get_data(as_text=True)
        self.assertEqual(response.status_code, 502)
        self.assertNotIn("abc", body)
        self.assertIn("[redacted]", body)

    def test_wsl_command_forwards_data_override_but_not_old_profile(self):
        with mock.patch.dict(os.environ, {"NIGHTWAY_BUS_DATA": "data/custom.json", "NIGHTWAY_GRAPH_PROFILE": "demo"}):
            command = web_app.wsl_nightway_command("./build/nightway")
        self.assertIn("NIGHTWAY_BUS_DATA=data/custom.json", command)
        self.assertFalse(any("NIGHTWAY_GRAPH_PROFILE" in item for item in command))

    def test_invalid_backend_rejected(self):
        with mock.patch.dict(os.environ, {"NIGHTWAY_BACKEND": "bad"}):
            with self.assertRaises(OSError):
                web_app.nightway_command()

    def test_backend_preflight_and_snapshot_age(self):
        self.assertEqual(web_app.source_age_days("2026-11-02", date(2026, 11, 30)), 28)
        self.assertIsNone(web_app.source_age_days("not-a-date", date(2026, 11, 30)))
        with mock.patch.object(web_app, "nightway_command", return_value=["wsl", "./build/nightway"]), \
             mock.patch.object(web_app.shutil, "which", return_value="C:/Windows/System32/wsl.exe"):
            self.assertEqual(web_app.backend_status()["state"], "ready")
        with mock.patch.object(web_app, "nightway_command", return_value=["wsl", "./build/nightway"]), \
             mock.patch.object(web_app.shutil, "which", return_value=None):
            self.assertEqual(web_app.backend_status()["state"], "missing-runtime")
        with mock.patch.object(web_app, "nightway_command", return_value=["wsl", "./build/missing-nightway"]), \
             mock.patch.object(web_app.shutil, "which", return_value="C:/Windows/System32/wsl.exe"):
            self.assertEqual(web_app.backend_status()["state"], "missing-binary")

        native = str(web_app.ROOT / "build" / "nightway.exe")
        with mock.patch.object(web_app, "nightway_command", return_value=[native]), \
             mock.patch.object(web_app.platform, "system", return_value="Windows"), \
             mock.patch.object(web_app.subprocess, "run", return_value=subprocess.CompletedProcess([], 1)) as probe:
            self.assertEqual(web_app.backend_status()["state"], "ready")
            self.assertEqual(probe.call_args.kwargs["input"], "")
        with mock.patch.object(web_app, "nightway_command", return_value=[native]), \
             mock.patch.object(web_app.platform, "system", return_value="Windows"), \
             mock.patch.object(web_app.subprocess, "run", return_value=subprocess.CompletedProcess([], 3221225781)):
            self.assertEqual(web_app.backend_status()["state"], "missing-runtime")

    def test_visualize_rejects_invalid_or_missing_route(self):
        self.assertEqual(self.client.post("/api/visualize", json={"routeId": "../bad"}).status_code, 400)
        self.assertEqual(self.client.post("/api/visualize", json={"routeId": "a" * 32}).status_code, 404)


if __name__ == "__main__":
    unittest.main()
