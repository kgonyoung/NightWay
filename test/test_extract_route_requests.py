import json
from pathlib import Path
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
import extract_route_requests


class ExtractRouteRequestsTest(unittest.TestCase):
    def result_file(self, directory, paths):
        result = Path(directory) / "result.json"
        result.write_text(json.dumps({"paths": paths}), encoding="utf-8")
        return result

    def test_extracts_movements_and_skips_non_road_steps(self):
        with tempfile.TemporaryDirectory() as directory:
            result = self.result_file(directory, [{"steps": [
                {"from": "a", "to": "b", "mode": "도보"},
                {"from": "b", "to": "c", "mode": "버스"},
                {"from": "b", "to": "b", "mode": "따릉이", "bikeAction": "대여"},
                {"from": "b", "to": "c", "mode": "따릉이", "bikeAction": "이동"},
                {"from": "c", "to": "c", "mode": "따릉이", "bikeAction": "반납"},
                {"from": "c", "to": "a", "mode": "택시"},
            ]}])
            requests, base_count = extract_route_requests.collect_requests(
                [result], {key: {} for key in "abc"},
            )
        self.assertEqual(base_count, 0)
        self.assertEqual(requests, [
            {"from": "a", "to": "b", "mode": "walk"},
            {"from": "b", "to": "c", "mode": "bike"},
            {"from": "c", "to": "a", "mode": "taxi"},
        ])

    def test_preserves_base_deduplicates_groups_and_adds_reverse(self):
        with tempfile.TemporaryDirectory() as directory:
            result = Path(directory) / "result.json"
            duplicate_path = {"steps": [{"from": "a", "to": "b", "mode": "도보"}]}
            result.write_text(json.dumps({
                "paths": [duplicate_path],
                "paretoPaths": [duplicate_path, {
                    "steps": [{"from": "b", "to": "c", "mode": "택시"}],
                }],
            }), encoding="utf-8")
            base = [{"from": "a", "to": "b", "mode": "walk"}]
            requests, base_count = extract_route_requests.collect_requests(
                [result], {key: {} for key in "abc"},
                base_requests=base, include_reverse=True,
            )
        self.assertEqual(base_count, 1)
        self.assertEqual(requests, [
            {"from": "a", "to": "b", "mode": "walk"},
            {"from": "b", "to": "a", "mode": "walk"},
            {"from": "b", "to": "c", "mode": "taxi"},
            {"from": "c", "to": "b", "mode": "taxi"},
        ])

    def test_rejects_unknown_result_node(self):
        with tempfile.TemporaryDirectory() as directory:
            result = self.result_file(directory, [{
                "steps": [{"from": "a", "to": "missing", "mode": "도보"}],
            }])
            with self.assertRaisesRegex(ValueError, "노드를 찾을 수 없습니다"):
                extract_route_requests.collect_requests([result], {"a": {}})

    def test_atomic_manifest_output(self):
        with tempfile.TemporaryDirectory() as directory:
            output = Path(directory) / "requests.json"
            payload = extract_route_requests.write_manifest(output, [
                {"from": "a", "to": "b", "mode": "walk"},
            ])
            saved = json.loads(output.read_text(encoding="utf-8"))
        self.assertEqual(saved, payload)
        self.assertEqual(saved["schemaVersion"], 1)


if __name__ == "__main__":
    unittest.main()
