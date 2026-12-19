"""Real executable argument validation; enabled by the integration switch."""
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
import web_app


@unittest.skipUnless(os.environ.get("NIGHTWAY_RUN_INTEGRATION") == "1", "requires freshly built C++ binary")
class CliIntegrationTest(unittest.TestCase):
    def run_cli(self, arguments):
        return subprocess.run([*web_app.nightway_command(), *arguments], cwd=ROOT, capture_output=True,
                              text=True, encoding="utf-8", errors="replace", timeout=30)

    def test_invalid_numbers_fail_cleanly(self):
        for value in ("-1", "abc", "1x", "1.5", "2147483648", "", "+10"):
            for index in (2, 3):
                with self.subTest(value=value, index=index):
                    args = ["N13_01", "N13_04", "2150", "0"]
                    args[index] = value
                    result = self.run_cli(args)
                    self.assertEqual(result.returncode, 1)
                    self.assertIn("입력 오류", result.stderr)
                    self.assertNotIn("terminate called", result.stderr)

    def test_partial_or_extra_arguments_show_usage(self):
        for args in (["N13_01"], ["N13_01", "N13_04", "2150"], ["s", "g", "0", "0", "out", "extra"]):
            with self.subTest(args=args):
                result = self.run_cli(args)
                self.assertEqual(result.returncode, 1)
                self.assertIn("사용법", result.stderr)

    def test_same_station_zero_budget_saves_empty_trip(self):
        output = ROOT / "output" / "routes"
        output.mkdir(exist_ok=True, parents=True)
        with tempfile.TemporaryDirectory(prefix="cli-test-", dir=output) as directory:
            path = Path(directory) / "results.json"
            result = self.run_cli(["SEOUL_STOP_113000414", "SEOUL_STOP_113000414", "0", "0", path.relative_to(ROOT).as_posix()])
            self.assertEqual(result.returncode, 0, result.stderr)
            import json
            data = json.loads(path.read_text(encoding="utf-8"))
            self.assertTrue(data["paretoSearch"]["complete"])
            self.assertEqual(len(data["paretoPaths"]), 1)
            self.assertEqual(data["paretoPaths"][0]["totalCost"], 0)
            self.assertEqual(data["paretoPaths"][0]["steps"], [])

    def test_official_schema_override_has_no_demo_models(self):
        output = ROOT / "output" / "routes"
        output.mkdir(exist_ok=True, parents=True)
        with tempfile.TemporaryDirectory(prefix="official-cli-", dir=output) as directory:
            import json
            directory_path = Path(directory)
            bus_path = directory_path / "official.json"
            result_path = directory_path / "result.json"
            bus_path.write_text(json.dumps({
                "schemaVersion": 2,
                "model": "official-route-stops",
                "fare": 2500,
                "routes": [{
                    "id": "SEOUL_ROUTE_TEST",
                    "name": "N-test",
                    "stops": [
                        {"id": "SEOUL_STOP_A", "name": "A", "lat": 37.5, "lng": 127.0},
                        {"id": "SEOUL_STOP_B", "name": "B", "lat": 37.51, "lng": 127.01},
                    ],
                }],
            }), encoding="utf-8")
            with mock.patch.dict(os.environ, {
                "NIGHTWAY_BUS_DATA": bus_path.relative_to(ROOT).as_posix(),
                "NIGHTWAY_ROUTING_CACHE": "",
                "NIGHTWAY_ROUTING_STRICT": "",
            }):
                result = self.run_cli([
                    "SEOUL_STOP_A", "SEOUL_STOP_B", "2500", "30",
                    result_path.relative_to(ROOT).as_posix(),
                ])
            self.assertEqual(result.returncode, 0, result.stderr)
            data = json.loads(result_path.read_text(encoding="utf-8"))
            self.assertEqual(data["dataModel"]["syntheticServices"], [])
            self.assertEqual(data["dataModel"]["sourceKind"], "official-static-snapshot")
            self.assertFalse(data["dataModel"]["prototype"])
            self.assertEqual(data["sourceSnapshot"]["kind"], "official-bus-route-stops")
            self.assertRegex(data["sourceSnapshot"]["fingerprint"], r"^[0-9a-f]{16}$")
            self.assertEqual(data["sourceSnapshot"]["routes"], 1)
            self.assertEqual(data["sourceSnapshot"]["stopOccurrences"], 2)
            self.assertEqual(data["budgetAnalysis"]["minimumRequiredCost"], 2500)
            self.assertEqual(data["budgetAnalysis"]["fastestAffordableCost"], 2500)
            self.assertEqual(data["budgetAnalysis"]["remainingAfterFastest"], 0)
            self.assertTrue(data["budgetAnalysis"]["affordable"])
            self.assertNotIn("bikeModel", data)
            self.assertNotIn("timeModel", data)
            self.assertTrue(any(path["steps"] for path in data["paths"]))

    def test_budget_boundaries_change_official_recommendations(self):
        output = ROOT / "output" / "routes"
        output.mkdir(exist_ok=True, parents=True)
        with tempfile.TemporaryDirectory(prefix="budget-cli-", dir=output) as directory:
            reports = {}
            for budget in (2499, 2500, 4999, 5000):
                path = Path(directory) / f"result-{budget}.json"
                result = self.run_cli([
                    "SEOUL_STOP_121000011", "SEOUL_STOP_100000365", str(budget), "30",
                    path.relative_to(ROOT).as_posix(),
                ])
                self.assertEqual(result.returncode, 0, result.stderr)
                import json
                reports[budget] = json.loads(path.read_text(encoding="utf-8"))
            self.assertEqual(reports[2499]["paretoPaths"], [])
            self.assertEqual(reports[2499]["budgetAnalysis"]["minimumRequiredCost"], 2500)
            self.assertEqual(reports[2499]["budgetAnalysis"]["shortfall"], 1)
            self.assertEqual([(p["totalCost"], p["totalTime"]) for p in reports[2500]["paretoPaths"]], [(2500, 47)])
            self.assertEqual([(p["totalCost"], p["totalTime"]) for p in reports[4999]["paretoPaths"]], [(2500, 47)])
            self.assertEqual([(p["totalCost"], p["totalTime"]) for p in reports[5000]["paretoPaths"]], [(2500, 47), (5000, 40)])
            self.assertEqual(reports[5000]["budgetAnalysis"]["fastestAffordableCost"], 5000)

    def test_removed_departure_and_timetable_flags_fail_cleanly(self):
        base=["N13_01","N13_04","2150","0","output/invalid-time-test.json"]
        for flags in (["--departure","24:00"],["--departure","1:00"],["--departure","23:60"],
                      ["--departure",""],["--timetable","23:50"],
                      ["--departure","23:50","--wrong","data/demo_timetables.json"]):
            with self.subTest(flags=flags):
                result=self.run_cli(base+flags)
                self.assertEqual(result.returncode,1)
                self.assertIn("사용법",result.stderr)
                self.assertNotIn("terminate called",result.stderr)

    def test_removed_timetable_input_does_not_save(self):
        output=ROOT/"output"/"routes"
        with tempfile.TemporaryDirectory(prefix="time-cli-",dir=output) as directory:
            import json
            path=Path(directory)/"result.json"
            plan=Path(directory)/"bad.json"
            plan.write_text(json.dumps({"synthetic":False}),encoding="utf-8")
            for source in ("data/does-not-exist.json",plan.relative_to(ROOT).as_posix()):
                result=self.run_cli(["N13_01","N13_04","2150","0",path.relative_to(ROOT).as_posix(),
                                     "--departure","23:50","--timetable",source])
                self.assertEqual(result.returncode,1,result.stderr)
                self.assertIn("사용법",result.stderr)
                self.assertFalse(path.exists())


if __name__ == "__main__":
    unittest.main()
