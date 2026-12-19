import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
import visualize


class ChartTest(unittest.TestCase):
    def test_prefer_real_pareto_candidates(self):
        paths = [{"algo":"dijkstra", "label":"old", "totalTime":40, "totalCost":200}]
        candidates = [{"algo":"pareto", "label":"추천 후보 1", "totalTime":30, "totalCost":100},
                      {"algo":"pareto", "label":"추천 후보 2", "totalTime":10, "totalCost":300}]
        data = {"paths":paths, "paretoPaths":candidates, "paretoSearch":{"complete":True}}
        self.assertEqual(visualize.display_paths(data), candidates)
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "chart.png"
            self.assertTrue(visualize.draw_chart(data, path))
            self.assertTrue(path.read_bytes().startswith(b"\x89PNG\r\n\x1a\n"))
            self.assertGreater(path.stat().st_size, 5000)

    def test_map_nodes_come_from_selected_pareto_routes(self):
        data = {"paths":[], "paretoPaths":[{"steps":[{
            "from":"a", "fromName":"a", "fromLat":37, "fromLng":127,
            "to":"b", "toName":"b", "toLat":37.01, "toLng":127,
        }]}]}
        self.assertEqual(set(visualize.extract_nodes(data)), {"a", "b"})

    def test_empty_chart_returns_false(self):
        with mock.patch.object(visualize.plt, "subplots") as figure:
            self.assertFalse(visualize.draw_chart({"paths":[]}))
            figure.assert_not_called()


if __name__ == "__main__":
    unittest.main()
