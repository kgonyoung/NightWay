import copy
import json
from pathlib import Path
import sys
import tempfile
import unittest
from unittest import mock

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT/"scripts"))
from result_validation import validate_results
from result_fixture import results, step, path
import visualize
import web_app


class ResultValidationTest(unittest.TestCase):
    def setUp(self): self.data=results()

    def test_valid_new_and_legacy_format(self):
        self.assertIs(validate_results(self.data),self.data)
        legacy=copy.deepcopy(self.data)
        for field in ("schemaVersion","fareModel","bikeModel","dataModel","paretoPaths","paretoSearch"):
            del legacy[field]
        for prefix in ("start","end"):
            del legacy["query"][prefix+"Lat"]; del legacy["query"][prefix+"Lng"]
        for item in legacy["paths"][0]["steps"]:
            for field in ("distance","bikeAction","routeId","busBoarding"): del item[field]
        validate_results(legacy)

    def test_same_location_zero_trip_and_unreachable_result(self):
        self.data["query"].update(end="s",endName="s",endLat=37.,endLng=127.)
        self.data["paths"]=[path([])]; self.data["paretoPaths"]=[path([],algo="pareto")]
        self.data["paretoSearch"]["candidateCount"]=1
        validate_results(self.data)
        self.data["paths"]=[]; self.data["paretoPaths"]=[]; self.data["paretoSearch"]["candidateCount"]=0
        validate_results(self.data)

    def test_version_and_container_types(self):
        for field,value in (("schemaVersion",True),("schemaVersion",3),("paths",{}),("paretoPaths",{}),
                            ("query",None),("fareModel",None),("bikeModel",None),("dataModel",None),("paretoSearch",None)):
            bad=copy.deepcopy(self.data); bad[field]=value
            with self.subTest(field=field,value=value),self.assertRaises(ValueError): validate_results(bad)

    def test_invalid_scalars_and_totals(self):
        for field,value in (("totalCost",True),("totalCost",0.0),("totalCost",-1),("totalTime",19),
                            ("totalDistance",float("nan")),("totalDistance",10**1000),("totalDistance",2),
                            ("totalWalkTime",19),("visitedCount",-1),("elapsedUs",True),("label",""),
                            ("busBoardings",1),("bikeRentals",1)):
            bad=copy.deepcopy(self.data); bad["paths"][0][field]=value
            with self.subTest(field=field),self.assertRaises(ValueError): validate_results(bad)

    def test_step_resource_types_and_coordinates(self):
        for field,value in (("cost",False),("time",-1),("distance",-1),("mode","flying"),
                            ("fromLat",float("nan")),("toLng",181),("fromLat",True),
                            ("toName",""),("routeId",1),("bikeAction","대여"),("busBoarding",True)):
            bad=copy.deepcopy(self.data); bad["paths"][0]["steps"][0][field]=value
            with self.subTest(field=field),self.assertRaises(ValueError): validate_results(bad)

    def test_connected_start_end_and_consistent_coordinates(self):
        for field,value in (("from","m"),("to","m"),("fromLng",127.001)):
            bad=copy.deepcopy(self.data); bad["paths"][0]["steps"][0][field]=value
            with self.subTest(field=field),self.assertRaises(ValueError): validate_results(bad)
        self.data["paths"][0]=path([])
        with self.assertRaises(ValueError): validate_results(self.data)

    def test_budget_and_walk_constraints(self):
        for key,value in (("budget",999),("maxWalkTime",19),("budget",False)):
            bad=copy.deepcopy(self.data); bad["query"][key]=value
            with self.subTest(key=key),self.assertRaises(ValueError): validate_results(bad)

    def test_budget_analysis_matches_paths_and_query(self):
        self.data["budgetAnalysis"]={"version":"budget-fit-v1","requestedBudget":5000,
            "affordable":True,"minimumRequiredCost":0,"shortfall":0,
            "fastestAffordableCost":0,"remainingAfterFastest":5000,"limitingConstraint":"none"}
        validate_results(self.data)
        mutations=(("requestedBudget",4999),("affordable",False),("minimumRequiredCost",1),
                   ("shortfall",1),("fastestAffordableCost",1),("remainingAfterFastest",4999),
                   ("limitingConstraint","budget"))
        for field,value in mutations:
            bad=copy.deepcopy(self.data); bad["budgetAnalysis"][field]=value
            with self.subTest(field=field),self.assertRaises(ValueError): validate_results(bad)

    def test_bike_without_rent_return_or_with_wrong_charge(self):
        bike=self.data["paretoPaths"][1]
        cases=[bike["steps"][1:],bike["steps"][:-1],
               [bike["steps"][0],step("s","g"),bike["steps"][2]],
               [{**bike["steps"][0],"cost":999},*bike["steps"][1:]],
               [bike["steps"][0],{**bike["steps"][1],"time":61},bike["steps"][2]],
               [{**bike["steps"][0],"to":"g"},*bike["steps"][1:]],
               [{**bike["steps"][0],"bikeAction":""},*bike["steps"][1:]]]
        for steps in cases:
            bad=copy.deepcopy(self.data); bad["paretoPaths"][1]=path(steps,algo="pareto")
            with self.subTest(actions=[s["bikeAction"] for s in steps]),self.assertRaises(ValueError): validate_results(bad)

    def test_bus_continuation_and_new_boarding(self):
        steps=[step("s","m","버스",2150,3,route="N",boarding=True),
               step("m","g","버스",0,3,route="N")]
        self.data["paths"]=[path(steps)]; self.data["paretoPaths"]=[]; self.data["paretoSearch"]["candidateCount"]=0
        validate_results(self.data)
        for field,value in (("cost",2150),("busBoarding",True)):
            bad=copy.deepcopy(self.data); bad["paths"][0]["steps"][1][field]=value
            bad["paths"][0]=path(bad["paths"][0]["steps"])
            with self.subTest(field=field),self.assertRaises(ValueError): validate_results(bad)
        self.data["paths"][0]["steps"][1].update(routeId="M",cost=2150,busBoarding=True)
        self.data["paths"][0]=path(self.data["paths"][0]["steps"])
        validate_results(self.data)

    def test_pareto_duplicate_and_dominated_candidates(self):
        for candidate in (copy.deepcopy(self.data["paretoPaths"][0]),
                          path([step(mode="택시",cost=1000,time=20)],algo="pareto")):
            bad=copy.deepcopy(self.data); bad["paretoPaths"].append(candidate); bad["paretoSearch"]["candidateCount"]=3
            with self.subTest(candidate=candidate["label"]),self.assertRaises(ValueError): validate_results(bad)

    def test_pareto_metadata_and_partial_candidates(self):
        self.data["paretoSearch"]["complete"]=False
        validate_results(self.data)
        for field,value in (("complete",1),("candidateCount",99),("objectives",["time"]),("generatedLabels",-1),
                            ("generatedLabels",19),("generatedLabels",100001)):
            bad=copy.deepcopy(self.data); bad["paretoSearch"][field]=value
            with self.subTest(field=field),self.assertRaises(ValueError): validate_results(bad)

    def test_source_and_simulation_metadata(self):
        for field,value in (("prototype","true"),("bikeSource",""),("bikeFetchedAt",123),
                            ("unknownReturnStations",3),("graphNodes",1),("bikeStations",True),
                            ("syntheticServices",["x","x"]),("estimatedTravelTimes",1)):
            bad=copy.deepcopy(self.data); bad["dataModel"][field]=value
            with self.subTest(field=field),self.assertRaises(ValueError): validate_results(bad)
        self.data["dataModel"].update(prototype=False,syntheticServices=["DEMO_TEST"])
        with self.assertRaises(ValueError): validate_results(self.data)

    def test_optional_source_snapshot_metadata_is_strictly_validated(self):
        self.data["sourceSnapshot"] = {
            "kind": "official-bus-route-stops", "sourceDate": "2026-11-30",
            "fingerprint": "0123456789abcdef", "routes": 14, "stopOccurrences": 2100,
        }
        validate_results(self.data)
        for field, value in (
            ("kind", "other"), ("sourceDate", "2026-99-99"),
            ("fingerprint", "ABC"), ("routes", 0), ("stopOccurrences", 1),
        ):
            bad = copy.deepcopy(self.data)
            bad["sourceSnapshot"][field] = value
            with self.subTest(field=field), self.assertRaises(ValueError):
                validate_results(bad)

    def test_load_results_fails_closed(self):
        with tempfile.TemporaryDirectory() as directory:
            file=Path(directory)/"bad.json"
            self.data["paths"][0]["totalCost"]=999
            file.write_text(json.dumps(self.data),encoding="utf-8")
            self.assertIsNone(visualize.load_results(file))

    def test_api_route_and_visualize_reject_corrupted_report(self):
        with tempfile.TemporaryDirectory() as directory,mock.patch.object(web_app,"ROUTES_DIR",Path(directory)), \
                mock.patch.object(web_app,"load_nodes",return_value=[{"id":"s"},{"id":"g"}]):
            def fake(start,end,budget,walk,output):
                file=Path(output)
                self.data["paths"][0]["totalTime"]=999
                file.write_text(json.dumps(self.data),encoding="utf-8")
                return mock.Mock(returncode=0,stdout="",stderr="")
            client=web_app.app.test_client()
            with mock.patch.object(web_app,"run_nightway",side_effect=fake):
                response=client.post("/api/route",json={"start":"s","end":"g","budget":5000,"maxWalk":30})
            self.assertEqual(response.status_code,500)
            self.assertIn("검증",response.get_json()["error"])
            self.assertEqual(list(Path(directory).iterdir()), [])
            route="a"*32
            route_dir=Path(directory)/route
            route_dir.mkdir()
            (route_dir/"results.json").write_text(json.dumps(self.data),encoding="utf-8")
            with mock.patch.object(web_app,"run_visualize") as run:
                response=client.post("/api/visualize",json={"routeId":route})
                self.assertEqual(response.status_code,500)
                run.assert_not_called()

    def with_alt(self):
        self.data["additionalPaths"]=[{**copy.deepcopy(self.data["paretoPaths"][1]),"algo":"alt","label":"ALT 최단시간"}]
        self.data["altSearch"]={"version":"directed-time-landmarks-v1","objective":"time","landmarks":["s"],
            "preprocessingUs":100,"distanceTableBytes":48,"complete":True,"verifiedAgainstDijkstra":True,
            "expandedLabels":10,"generatedLabels":20,"elapsedUs":20,"candidateCount":1,
            "preprocessingReusedAcrossQueries":False}
        return self.data

    def test_alt_valid_and_corrupted_path_rejected(self):
        validate_results(self.with_alt())
        self.data["additionalPaths"][0]["totalTime"]=999
        with self.assertRaises(ValueError): validate_results(self.data)

    def test_alt_missing_or_invalid_metadata_rejected(self):
        original=copy.deepcopy(self.with_alt())
        for field,value in (("version","bad"),("objective","cost"),("landmarks",["s","s"]),
                            ("distanceTableBytes",0),("complete",False),("verifiedAgainstDijkstra",False),
                            ("candidateCount",2),("elapsedUs",1),("expandedLabels",21)):
            bad=copy.deepcopy(original); bad["altSearch"][field]=value
            with self.subTest(field=field),self.assertRaises(ValueError): validate_results(bad)
        del self.data["altSearch"]
        with self.assertRaises(ValueError): validate_results(self.data)

    def test_alt_must_match_complete_pareto_time_minimum(self):
        self.with_alt()
        self.data["additionalPaths"]=[{**copy.deepcopy(self.data["paths"][0]),"algo":"alt"}]
        with self.assertRaises(ValueError): validate_results(self.data)


if __name__ == "__main__": unittest.main()
