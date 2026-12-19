"""Real benchmark subprocess, opt-in with the regular integration suite."""
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT/"scripts"))
import benchmark


@unittest.skipUnless(os.environ.get("NIGHTWAY_RUN_INTEGRATION")=="1","requires freshly built benchmark binary")
class BenchmarkIntegrationTest(unittest.TestCase):
    def setUp(self):
        parent=ROOT/"output/benchmarks"; parent.mkdir(parents=True,exist_ok=True)
        self.temp=tempfile.TemporaryDirectory(prefix="benchmark-test-",dir=parent)
        self.directory=Path(self.temp.name)
        self.backend=os.environ.get("NIGHTWAY_BACKEND","native")

    def tearDown(self): self.temp.cleanup()

    def run_benchmark(self,cases,repeats="2",warmups="1"):
        file=self.directory/"cases.json"; file.write_text(json.dumps({"cases":cases}),encoding="utf-8")
        output=self.directory/"result.json"
        command=[sys.executable,"scripts/benchmark.py","--backend",self.backend,"--cases",str(file),
                 "--repeats",repeats,"--warmups",warmups,"--output",str(output)]
        return subprocess.run(command,cwd=ROOT,text=True,encoding="utf-8",capture_output=True,timeout=60),output

    def test_real_samples_and_graph_shared_with_cli(self):
        cases=[{"id":"bus","start":"SEOUL_STOP_113000414","end":"SEOUL_STOP_101000028","budget":2500,"maxWalk":30},
               {"id":"same","start":"SEOUL_STOP_113000414","end":"SEOUL_STOP_113000414","budget":0,"maxWalk":0}]
        result,file=self.run_benchmark(cases)
        self.assertEqual(result.returncode,0,result.stderr)
        data=json.loads(file.read_text(encoding="utf-8"))
        self.assertEqual((data["graph"]["nodes"],data["graph"]["edges"]),(1490,6768))
        self.assertFalse(data["prototype"])
        benchmark.validate_and_summarize(data,cases,2,1)
        self.assertTrue(data["provenance"]["sourceSha256"])
        for method in data["cases"][0]["methods"].values():
            self.assertEqual([(p["cost"],p["time"]) for p in method["outcome"]],[(2500,29)])
        for method in data["cases"][1]["methods"].values():
            self.assertEqual([(p["cost"],p["time"]) for p in method["outcome"]],[(0,0)])
        self.assertIn("휴리스틱 준비",file.with_suffix(".md").read_text(encoding="utf-8"))

    def test_invalid_node_or_counts_preserve_previous_report(self):
        file=self.directory/"result.json"; file.write_text("existing report",encoding="utf-8")
        cases=[{"id":"bad","start":"unknown","end":"SEOUL_STOP_101000028","budget":2500,"maxWalk":30}]
        for repeats in ("2","0"):
            result,output=self.run_benchmark(cases,repeats=repeats)
            self.assertNotEqual(result.returncode,0)
            self.assertEqual(output.read_text(encoding="utf-8"),"existing report")


if __name__=="__main__": unittest.main()
