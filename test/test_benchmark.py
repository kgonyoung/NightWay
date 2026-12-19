import copy
import json
from pathlib import Path
import sys
import tempfile
import unittest
from unittest import mock

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT/"scripts"))
import benchmark


class BenchmarkTest(unittest.TestCase):
    def setUp(self):
        self.cases=[{"id":"test","start":"s","end":"g","budget":100,"maxWalk":30}]
        self.report={"schemaVersion":1,"prototype":True,"repeats":2,"warmups":1,
                     "compiler":{},"graph":{"nodes":2,"edges":2,"constructionUs":1,"minimumMinutesPerKm":1},
                     "cases":[{"query":self.cases[0],"verified":True,"methods":{}}]}
        for index,name in enumerate(benchmark.METHODS):
            pairs=[(1,4),(10,1)] if name=="pareto" else [(10,1)] if name.endswith("time") else [(1,4)]
            self.report["cases"][0]["methods"][name]={
                "samples":[{"round":i,"orderPosition":(index-i-1)%5,"wallNs":1000+i,
                             "engineUs":1,"heuristicSetupUs":int(name=="astar_time"),
                             "expandedLabels":2,"generatedLabels":3} for i in range(2)],
                "outcome":[{"cost":c,"time":t,"steps":[]} for c,t in pairs]}

    def validate(self,report=None): return benchmark.validate_and_summarize(report or self.report,self.cases,2,1)

    def test_statistics_and_nearest_rank_p95(self):
        value=benchmark.summarize(list(range(1,21)))
        self.assertEqual((value["median"],value["mean"],value["p95"]),(10.5,10.5,19))
        self.assertEqual(benchmark.summarize([0])["p95"],0)

    def test_bad_statistics(self):
        for values in ([],[-1],[float("nan")],[True],[float("inf")],[10**1000]):
            with self.subTest(values=values),self.assertRaises(ValueError): benchmark.summarize(values)

    def test_valid_samples_and_outcomes_are_summarized(self):
        result=self.validate()
        self.assertEqual(result["cases"][0]["methods"]["astar_time"]["summary"]["wallNs"]["median"],1000.5)

    def test_metadata_query_or_method_mismatch(self):
        for field,value in (("schemaVersion",True),("prototype",None),("repeats",3),("warmups",True),("graph",None)):
            bad=copy.deepcopy(self.report); bad[field]=value
            with self.subTest(field=field),self.assertRaises(ValueError): self.validate(bad)
        for change in (lambda c:c.update(verified=False),lambda c:c.update(query={}),lambda c:c["methods"].pop("pareto")):
            bad=copy.deepcopy(self.report); change(bad["cases"][0])
            with self.assertRaises(ValueError): self.validate(bad)

    def test_missing_repeated_or_misordered_sample(self):
        for change in (lambda s:s.pop(),lambda s:s[0].update(round=1),lambda s:s[0].update(orderPosition=1)):
            bad=copy.deepcopy(self.report); change(bad["cases"][0]["methods"]["dijkstra_cost"]["samples"])
            with self.assertRaises(ValueError): self.validate(bad)

    def test_invalid_statistics_rejected(self):
        for key,value in (("wallNs",False),("engineUs",-1),("expandedLabels",4),("heuristicSetupUs",2)):
            bad=copy.deepcopy(self.report); bad["cases"][0]["methods"]["astar_time"]["samples"][0][key]=value
            with self.subTest(field=key),self.assertRaises(ValueError): self.validate(bad)
        self.report["cases"][0]["methods"]["dijkstra_time"]["samples"][0]["heuristicSetupUs"]=1
        with self.assertRaises(ValueError): self.validate()

    def test_wrong_objective_or_dominated_frontier_rejected(self):
        for name,outcome in (("astar_time",[{"cost":1,"time":4,"steps":[]}]),
                             ("pareto",[{"cost":1,"time":4,"steps":[]},{"cost":10,"time":4,"steps":[]}])):
            bad=copy.deepcopy(self.report); bad["cases"][0]["methods"][name]["outcome"]=outcome
            with self.subTest(name=name),self.assertRaises(ValueError): self.validate(bad)

    def test_case_input_types_and_duplicates(self):
        with tempfile.TemporaryDirectory() as directory:
            file=Path(directory)/"cases.json"
            for cases in ([],self.cases*2,[{**self.cases[0],"budget":1.0}],[{**self.cases[0],"start":""}]):
                file.write_text(json.dumps({"cases":cases}),encoding="utf-8")
                with self.subTest(cases=cases),self.assertRaises(ValueError): benchmark.load_cases(file)
            file.write_text(json.dumps({"cases":self.cases}),encoding="utf-8")
            self.assertEqual(benchmark.load_cases(file),self.cases)

    def test_hash_changes_with_file_contents(self):
        with tempfile.TemporaryDirectory() as directory:
            file=Path(directory)/"input"
            file.write_bytes(b"a"); before=benchmark.file_hash(file)
            file.write_bytes(b"b")
            self.assertNotEqual(before,benchmark.file_hash(file))
            self.assertEqual(len(before),64)

    def test_atomic_publish_failure_preserves_previous_report(self):
        with tempfile.TemporaryDirectory() as directory:
            file=Path(directory)/"report.json"; file.write_text("old",encoding="utf-8")
            with mock.patch.object(Path,"replace",side_effect=OSError("replace failed")),self.assertRaises(OSError):
                benchmark.atomic_write(file,"new")
            self.assertEqual(file.read_text(encoding="utf-8"),"old")
            self.assertEqual(list(Path(directory).iterdir()),[file])

    def test_report_has_units_and_simulation_limitations(self):
        self.validate(); self.report.update(recordedAt="test",provenance={"backend":"wsl","freshlyBuilt":True})
        rendered=benchmark.markdown(self.report)
        self.assertIn("p95",rendered); self.assertIn("독립 정답 증명은 아니다",rendered)
        self.assertIn("휴리스틱 준비",rendered)
        self.report["cases"][0]["query"]["id"]="<script>[test](https://bad.example)</script>"
        rendered=benchmark.markdown(self.report)
        self.assertNotIn("<script>",rendered); self.assertIn("\\[test\\]",rendered)

    def test_unreachable_outcomes_still_have_measurements(self):
        for method in self.report["cases"][0]["methods"].values(): method["outcome"]=[]
        self.validate(); self.report.update(recordedAt="test",provenance={"backend":"wsl","freshlyBuilt":False})
        self.assertIn("경로 없음",benchmark.markdown(self.report))

    def alt_report(self):
        self.report["schemaVersion"]=2
        self.report["alt"]={"objective":"time","landmarks":["s"],"preprocessingUs":100,
                            "distanceTableBytes":32,"reusedAcrossQueries":True}
        methods=self.report["cases"][0]["methods"]
        methods["alt_time"]=copy.deepcopy(methods["astar_time"])
        for index,name in enumerate(benchmark.ALT_METHODS):
            for i,sample in enumerate(methods[name]["samples"]): sample["orderPosition"]=(index-i-1)%6
        return self.report

    def test_alt_report_preparation_is_separate_and_rendered(self):
        self.alt_report(); self.validate()
        self.report.update(recordedAt="test",provenance={"backend":"wsl","freshlyBuilt":True})
        rendered=benchmark.markdown(self.report)
        self.assertIn("ALT 시간",rendered); self.assertIn("최초 전처리",rendered)
        self.assertIn("포함되지 않는다",rendered)

    def test_alt_metadata_and_method_must_be_valid(self):
        original=copy.deepcopy(self.alt_report())
        for field,value in (("objective","cost"),("landmarks",["s","s"]),("landmarks",[""]),
                            ("distanceTableBytes",0),("preprocessingUs",True),("reusedAcrossQueries",False)):
            bad=copy.deepcopy(original); bad["alt"][field]=value
            with self.subTest(field=field),self.assertRaises(ValueError): self.validate(bad)
        bad=copy.deepcopy(original); del bad["cases"][0]["methods"]["alt_time"]
        with self.assertRaises(ValueError): self.validate(bad)

    def test_alt_wrong_answer_rejected(self):
        self.alt_report()
        self.report["cases"][0]["methods"]["alt_time"]["outcome"]=[{"cost":1,"time":4,"steps":[]}]
        with self.assertRaises(ValueError): self.validate()


if __name__=="__main__": unittest.main()
