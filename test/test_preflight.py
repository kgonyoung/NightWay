import sys
import unittest
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))

import preflight  # noqa: E402


def status_fixture():
    return {
        "backend": {"state": "ready", "kind": "wsl"},
        "bus": {
            "model": "official-route-stops",
            "routes": 14,
            "stops": 2100,
            "sourceDate": "2026-11-02",
            "sourceAgeDays": 28,
            "serviceWindows": {"state": "ready", "routes": 14},
            "routeShapes": {"state": "missing"},
            "liveArrivals": {"state": "key-missing"},
        },
    }


class PreflightTest(unittest.TestCase):
    def test_optional_integrations_warn_but_core_is_ready(self):
        report = preflight.build_report(status_fixture())
        self.assertTrue(report["ok"])
        self.assertEqual(report["failures"], [])
        self.assertEqual(len(report["warnings"]), 2)
        text = preflight.render_text(report)
        self.assertIn("READY", text)
        self.assertIn("14개 노선, 2,100개", text)
        self.assertIn("28일 경과", text)

    def test_optional_integrations_can_be_required(self):
        report = preflight.build_report(
            status_fixture(), require_route_shapes=True, require_live_arrivals=True
        )
        self.assertFalse(report["ok"])
        self.assertEqual(len(report["failures"]), 2)
        self.assertEqual(report["warnings"], [])

    def test_missing_backend_or_bus_is_core_failure(self):
        status = status_fixture()
        status["backend"] = {"state": "missing-runtime", "kind": "wsl"}
        status["bus"]["routes"] = 0
        report = preflight.build_report(status)
        self.assertFalse(report["ok"])
        self.assertEqual(len(report["failures"]), 2)

    def test_report_never_needs_or_exposes_credentials(self):
        status = status_fixture()
        status["bus"]["liveArrivals"] = {
            "state": "ready", "configured": True, "transportSecurity": "https"
        }
        report = preflight.build_report(status)
        self.assertNotIn("serviceKey", str(report))
        self.assertNotIn("SEOUL_BUS_API_KEY", str(report))

    def test_failed_report_with_unknown_counts_still_renders(self):
        status = status_fixture()
        status["bus"]["routes"] = None
        status["bus"]["stops"] = "unknown"
        report = preflight.build_report(status)
        self.assertFalse(report["ok"])
        self.assertIn("노선 수 확인 불가, 정류소 순서 수 확인 불가", preflight.render_text(report))

    def test_artifact_health_is_summarized_without_route_ids(self):
        summary = {
            "total": 10, "valid": 8, "invalid": 1, "missing": 1,
            "protected": 2, "unsafe": 0, "withIssues": 2,
            "ignored": 0, "pending": 0, "totalBytes": 1234,
        }
        report = preflight.build_report(status_fixture(), artifact_summary=summary)
        self.assertTrue(report["ok"])
        self.assertEqual(report["optional"]["routeArtifacts"]["state"], "attention")
        self.assertEqual(len(report["warnings"]), 3)
        self.assertNotIn("routeId", str(report))
        self.assertIn("정상 8/전체 10", preflight.render_text(report))

        strict = preflight.build_report(
            status_fixture(), artifact_summary=summary, require_artifacts_clean=True
        )
        self.assertFalse(strict["ok"])
        self.assertEqual(len(strict["failures"]), 1)


if __name__ == "__main__":
    unittest.main()
