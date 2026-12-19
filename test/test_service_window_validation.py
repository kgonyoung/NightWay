import copy
import json
import sys
import unittest
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))

from data_validation import validate_bus  # noqa: E402
from service_window_validation import validate_service_windows  # noqa: E402


class ServiceWindowValidationTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.windows = json.loads((ROOT / "data/nightbus_service_windows.json").read_text(encoding="utf-8"))
        cls.bus = validate_bus(json.loads((ROOT / "data/nightbus_official.json").read_text(encoding="utf-8")))

    def test_current_official_service_windows_match_all_official_routes(self):
        result = validate_service_windows(copy.deepcopy(self.windows), self.bus)
        self.assertEqual(len(result["services"]), 14)
        self.assertTrue(result["advisoryOnly"])
        self.assertFalse(result["directionSpecific"])
        self.assertFalse(result["exactDepartures"])

    def test_rejects_using_route_level_ranges_as_exact_departures(self):
        data = copy.deepcopy(self.windows)
        data["exactDepartures"] = True
        with self.assertRaisesRegex(ValueError, "참고 전용"):
            validate_service_windows(data, self.bus)

    def test_rejects_invalid_overnight_window(self):
        data = copy.deepcopy(self.windows)
        data["services"][0]["lastDeparture"] = "22:00"
        with self.assertRaisesRegex(ValueError, "운행시간"):
            validate_service_windows(data, self.bus)

    def test_rejects_route_set_drift_from_official_stop_snapshot(self):
        data = copy.deepcopy(self.windows)
        data["services"].pop()
        with self.assertRaisesRegex(ValueError, "노선 집합"):
            validate_service_windows(data, self.bus)

    def test_rejects_duplicate_route_id(self):
        data = copy.deepcopy(self.windows)
        data["services"][1]["routeId"] = data["services"][0]["routeId"]
        with self.assertRaisesRegex(ValueError, "중복"):
            validate_service_windows(data, self.bus)


if __name__ == "__main__":
    unittest.main()
