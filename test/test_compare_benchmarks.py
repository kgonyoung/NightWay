import copy
from pathlib import Path
import sys
import unittest

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT/"scripts"))
import compare_benchmarks
import test_benchmark


class CompareBenchmarkTest(unittest.TestCase):
    def setUp(self):
        fixture=test_benchmark.BenchmarkTest(); fixture.setUp()
        self.before=fixture.report
        self.before.update(recordedAt="before",provenance={"freshlyBuilt":True,"backend":"wsl","buildFlags":["-O2"],
                           "runnerOS":"Windows","sha256":{key:"a"*64 for key in ("cases","nightbus","bikes","binary")},
                           "sourceSha256":{"src/graph.cpp":"old"}})
        self.after=copy.deepcopy(self.before); self.after["recordedAt"]="after"
        self.after["provenance"]["sourceSha256"]["src/graph.cpp"]="new"
        for method in self.after["cases"][0]["methods"].values():
            for sample in method["samples"]: sample["wallNs"]-=100

    def test_verified_comparison_and_changed_source(self):
        value=compare_benchmarks.compare(self.before,self.after)
        self.assertTrue(value["verifiedSameQueriesOutcomesAndExpansion"])
        self.assertEqual(value["changedSources"],["src/graph.cpp"])
        self.assertLess(value["cases"][0]["methods"]["astar_time"]["changePercent"],0)
        self.assertIn("통계 검정은 아니다",compare_benchmarks.markdown(value))

    def test_different_input_or_build_conditions_rejected(self):
        for change in (lambda d:d["provenance"]["sha256"].update(bikes="b"*64),
                       lambda d:d["provenance"].update(freshlyBuilt=False),
                       lambda d:d["provenance"].update(buildFlags=["-O0"]),
                       lambda d:d["compiler"].update(version="different"),
                       lambda d:d["graph"].update(nodes=3)):
            bad=copy.deepcopy(self.after); change(bad)
            with self.assertRaises(ValueError): compare_benchmarks.compare(self.before,bad)

    def test_changed_route_steps_cannot_be_reported_as_speed_only(self):
        self.after["cases"][0]["methods"]["astar_time"]["outcome"][0]["steps"]=["changed"]
        with self.assertRaises(ValueError): compare_benchmarks.compare(self.before,self.after)

    def test_changed_expansion_cannot_pass_cache_only_comparison(self):
        self.after["cases"][0]["methods"]["astar_time"]["samples"][0]["expandedLabels"]=1
        with self.assertRaises(ValueError): compare_benchmarks.compare(self.before,self.after)

    def test_zero_time_does_not_divide_by_zero(self):
        for data in (self.before,self.after):
            for sample in data["cases"][0]["methods"]["dijkstra_cost"]["samples"]: sample["wallNs"]=0
        value=compare_benchmarks.compare(self.before,self.after)
        self.assertIsNone(value["cases"][0]["methods"]["dijkstra_cost"]["changePercent"])

    def add_alt(self,data):
        data["schemaVersion"]=2
        data["alt"]={"objective":"time","landmarks":["s"],"distanceTableBytes":32,
                     "preprocessingUs":100,"reusedAcrossQueries":True}
        methods=data["cases"][0]["methods"]
        methods["alt_time"]=copy.deepcopy(methods["astar_time"])
        for index,name in enumerate(test_benchmark.benchmark.ALT_METHODS):
            for i,sample in enumerate(methods[name]["samples"]): sample["orderPosition"]=(index-i-1)%6

    def test_different_benchmark_versions_cannot_silently_skip_alt(self):
        self.add_alt(self.after)
        with self.assertRaises(ValueError): compare_benchmarks.compare(self.before,self.after)

    def test_alt_comparison_requires_same_index_and_checks_its_expansion(self):
        for data in (self.before,self.after): self.add_alt(data)
        comparison=compare_benchmarks.compare(self.before,self.after)
        self.assertIn("alt_time",comparison["cases"][0]["methods"])
        self.assertIn("ALT 시간",compare_benchmarks.markdown(comparison))
        for change in (lambda d:d["alt"].update(landmarks=["g"]),
                       lambda d:d["cases"][0]["methods"]["alt_time"]["samples"][0].update(expandedLabels=1)):
            bad=copy.deepcopy(self.after); change(bad)
            with self.assertRaises(ValueError): compare_benchmarks.compare(self.before,bad)


if __name__=="__main__": unittest.main()
