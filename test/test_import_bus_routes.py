import csv
import json
import sys
import tempfile
import unittest
import zipfile
from pathlib import Path
from unittest import mock


ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))

import import_bus_routes as importer  # noqa: E402


HEADER = ["노선ID", "노선명", "순번", "정류소ID", "정류소명", "X좌표", "Y좌표"]


def sample_rows():
    return [
        ["서울시 노선별 정류소"],
        HEADER,
        ["1001", "N13", "1", "2001", "첫 정류소", "127.0", "37.5"],
        ["1001", "N13", "2", "2002", "둘째 정류소", "127.1", "37.6"],
        ["1002", "N37", "1", "2002", "둘째 정류소", "127.1", "37.6"],
        ["1002", "N37", "2", "2003", "셋째 정류소", "127.2", "37.7"],
        ["1003", "100", "1", "2004", "일반 정류소", "127.3", "37.8"],
        ["1003", "100", "2", "2005", "일반 종점", "127.4", "37.9"],
        ["1004", "N6000", "1", "2006", "공항 야간 정류소", "127.5", "37.8"],
        ["1004", "N6000", "2", "2007", "공항 야간 종점", "127.6", "37.9"],
    ]


def xlsx_column(index):
    result = ""
    value = index + 1
    while value:
        value, remainder = divmod(value - 1, 26)
        result = chr(65 + remainder) + result
    return result


def write_inline_xlsx(path, rows):
    xml_rows = []
    for row_number, row in enumerate(rows, start=1):
        cells = []
        for column, value in enumerate(row):
            reference = f"{xlsx_column(column)}{row_number}"
            escaped = (str(value).replace("&", "&amp;").replace("<", "&lt;")
                       .replace(">", "&gt;"))
            cells.append(f'<c r="{reference}" t="inlineStr"><is><t>{escaped}</t></is></c>')
        xml_rows.append(f'<row r="{row_number}">{"".join(cells)}</row>')
    worksheet = ('<?xml version="1.0" encoding="UTF-8"?>'
                 '<worksheet xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main">'
                 f'<sheetData>{"".join(xml_rows)}</sheetData></worksheet>')
    with zipfile.ZipFile(path, "w") as archive:
        archive.writestr("xl/worksheets/sheet1.xml", worksheet)


class ImportBusRoutesTest(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.directory = Path(self.temporary.name)

    def tearDown(self):
        self.temporary.cleanup()

    def write_csv(self, rows=None, encoding="utf-8-sig"):
        path = self.directory / "routes.csv"
        with path.open("w", encoding=encoding, newline="") as output:
            csv.writer(output).writerows(rows or sample_rows())
        return path

    def test_csv_import_selects_night_routes_and_records_provenance(self):
        snapshot = importer.build_snapshot(
            importer.read_rows(self.write_csv()), 2500, "2026-11-02"
        )

        self.assertEqual([route["name"] for route in snapshot["routes"]], ["N13", "N37"])
        self.assertEqual(snapshot["fare"], 2500)
        self.assertEqual(snapshot["sourceDate"], "2026-11-02")
        self.assertEqual(snapshot["model"], "official-route-stops")
        self.assertEqual(snapshot["routes"][0]["id"], "SEOUL_ROUTE_1001")
        self.assertEqual(snapshot["routes"][0]["stops"][0]["id"], "SEOUL_STOP_2001")
        self.assertEqual(snapshot["routes"][0]["stops"][1]["sequence"], 2)
        self.assertNotIn("100", [route["name"] for route in snapshot["routes"]])
        self.assertNotIn("N6000", [route["name"] for route in snapshot["routes"]])

    def test_cp949_csv_and_custom_route_pattern_are_supported(self):
        rows = sample_rows()
        snapshot = importer.build_snapshot(
            importer.read_rows(self.write_csv(rows, "cp949")),
            1000,
            "2026-11-02",
            route_pattern=r"^100$",
        )
        self.assertEqual([route["name"] for route in snapshot["routes"]], ["100"])

    def test_xlsx_inline_strings_are_read_without_third_party_dependency(self):
        source = self.directory / "routes.xlsx"
        write_inline_xlsx(source, sample_rows())

        snapshot = importer.build_snapshot(importer.read_rows(source), 2500, "2026-11-02")

        self.assertEqual(len(snapshot["routes"]), 2)
        self.assertEqual(sum(len(route["stops"]) for route in snapshot["routes"]), 4)

    def test_bad_rows_and_duplicate_sequence_are_rejected(self):
        mutations = []
        bad_coordinate = sample_rows()
        bad_coordinate[3][5] = "999"
        mutations.append((bad_coordinate, "X좌표"))
        duplicate_sequence = sample_rows()
        duplicate_sequence[3][2] = "1"
        mutations.append((duplicate_sequence, "중복"))
        conflicting_stop = sample_rows()
        conflicting_stop[4][4] = "다른 이름"
        mutations.append((conflicting_stop, "다릅니다"))

        for rows, message in mutations:
            with self.subTest(message=message), self.assertRaisesRegex(ValueError, message):
                importer.build_snapshot(rows, 2500, "2026-11-02")

    def test_metadata_and_missing_route_fail_closed(self):
        for fare, date, pattern in [(-1, "2026-11-02", r"^N"), (2500, "20261102", r"^N"),
                                    (2500, "2026-11-02", "[")]:
            with self.subTest(fare=fare, date=date, pattern=pattern), self.assertRaises(ValueError):
                importer.build_snapshot(sample_rows(), fare, date, pattern)
        with self.assertRaisesRegex(ValueError, "맞는 노선이 없"):
            importer.build_snapshot(sample_rows(), 2500, "2026-11-02", r"^Z")

    def test_atomic_save_requires_explicit_replace(self):
        destination = self.directory / "official.json"
        destination.write_text("preserved", encoding="utf-8")
        snapshot = importer.build_snapshot(sample_rows(), 2500, "2026-11-02")

        with self.assertRaisesRegex(ValueError, "--replace"):
            importer.save_snapshot(snapshot, destination)
        self.assertEqual(destination.read_text(encoding="utf-8"), "preserved")

        importer.save_snapshot(snapshot, destination, replace=True)
        self.assertEqual(json.loads(destination.read_text(encoding="utf-8"))["fare"], 2500)
        self.assertEqual(list(self.directory.glob("*.tmp")), [])

    def test_atomic_replace_failure_preserves_destination(self):
        destination = self.directory / "official.json"
        destination.write_text("preserved", encoding="utf-8")
        snapshot = importer.build_snapshot(sample_rows(), 2500, "2026-11-02")

        with mock.patch.object(Path, "replace", side_effect=OSError("locked")), self.assertRaises(OSError):
            importer.save_snapshot(snapshot, destination, replace=True)

        self.assertEqual(destination.read_text(encoding="utf-8"), "preserved")
        self.assertEqual(list(self.directory.glob("*.tmp")), [])

    def test_corrupt_or_unknown_input_is_rejected(self):
        broken = self.directory / "broken.xlsx"
        broken.write_bytes(b"not a zip")
        with self.assertRaisesRegex(ValueError, "엑셀"):
            importer.read_rows(broken)
        unknown = self.directory / "routes.pdf"
        unknown.write_bytes(b"pdf")
        with self.assertRaisesRegex(ValueError, "xlsx"):
            importer.read_rows(unknown)


if __name__ == "__main__":
    unittest.main()
