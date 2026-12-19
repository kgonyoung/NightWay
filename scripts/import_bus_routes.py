"""Import official Seoul route-stop files without replacing demo data by default.

The Seoul Data Hub publishes route-stop snapshots as XLSX and CSV files. This
tool accepts either format, selects route names (night routes by default),
validates every selected row, and writes a NightWay-compatible JSON snapshot
atomically. It deliberately does not guess a fare or overwrite data/nightbus.json.
"""
from __future__ import annotations

import argparse
import csv
import json
import math
import re
import uuid
import zipfile
from collections import defaultdict
from datetime import datetime, timezone
from pathlib import Path
from xml.etree import ElementTree

from data_validation import validate_bus


OFFICIAL_SOURCE_URL = "https://data.seoul.go.kr/dataList/OA-1095/L/1/datasetView.do"
REQUIRED_FIELDS = ("route_id", "route_name", "sequence", "stop_id", "stop_name", "lng", "lat")
ALIASES = {
    "route_id": ("노선id", "routeid", "노선아이디"),
    "route_name": ("노선명", "routenm", "노선번호", "busrouteabbr"),
    "sequence": ("순번", "sttnsn", "정류소순번", "seq", "순서"),
    "stop_id": ("정류소id", "sttnid", "정류장id", "stationid", "nodeid", "정류소아이디"),
    "stop_name": ("정류소명", "sttnnm", "정류장명", "stationnm"),
    "lng": ("x좌표", "xcrd", "gpsx", "경도", "longitude", "tmx"),
    "lat": ("y좌표", "ycrd", "gpsy", "위도", "latitude", "tmy"),
}


def normalized_header(value: object) -> str:
    return re.sub(r"[^0-9a-z가-힣]", "", str(value or "").strip().lower())


NORMALIZED_ALIASES = {
    field: {normalized_header(alias) for alias in aliases}
    for field, aliases in ALIASES.items()
}


def excel_column_index(reference: str) -> int:
    letters = re.match(r"[A-Za-z]+", reference or "")
    if not letters:
        raise ValueError("엑셀 셀 위치가 잘못되었습니다.")
    value = 0
    for letter in letters.group(0).upper():
        value = value * 26 + ord(letter) - ord("A") + 1
    return value - 1


def _xlsx_shared_strings(archive: zipfile.ZipFile) -> list[str]:
    try:
        root = ElementTree.fromstring(archive.read("xl/sharedStrings.xml"))
    except KeyError:
        return []
    return ["".join(node.text or "" for node in item.iter() if node.tag.endswith("}t"))
            for item in root]


def _xlsx_cell_value(cell, shared: list[str]) -> str:
    kind = cell.attrib.get("t")
    if kind == "inlineStr":
        return "".join(node.text or "" for node in cell.iter() if node.tag.endswith("}t"))
    value = next((node.text or "" for node in cell if node.tag.endswith("}v")), "")
    if kind == "s" and value:
        try:
            return shared[int(value)]
        except (IndexError, ValueError) as error:
            raise ValueError("엑셀 공유 문자열 참조가 잘못되었습니다.") from error
    return value


def read_xlsx_rows(path: Path) -> list[list[str]]:
    if path.stat().st_size > 50 * 1024 * 1024:
        raise ValueError("엑셀 파일이 50MB 안전 한도를 넘었습니다.")
    try:
        with zipfile.ZipFile(path) as archive:
            if sum(item.file_size for item in archive.infolist()) > 100 * 1024 * 1024:
                raise ValueError("엑셀 압축 해제 크기가 100MB 안전 한도를 넘었습니다.")
            shared = _xlsx_shared_strings(archive)
            worksheets = sorted(name for name in archive.namelist()
                                if re.fullmatch(r"xl/worksheets/sheet\d+\.xml", name))
            if not worksheets:
                raise ValueError("엑셀 워크시트가 없습니다.")
            candidates = []
            for worksheet in worksheets:
                root = ElementTree.fromstring(archive.read(worksheet))
                rows = []
                for row in (node for node in root.iter() if node.tag.endswith("}row")):
                    values: list[str] = []
                    for cell in (node for node in row if node.tag.endswith("}c")):
                        index = excel_column_index(cell.attrib.get("r", ""))
                        if index > 500:
                            raise ValueError("엑셀 열 수가 안전 한도를 넘었습니다.")
                        values.extend([""] * (index + 1 - len(values)))
                        values[index] = _xlsx_cell_value(cell, shared)
                    rows.append(values)
                candidates.append(rows)
    except (OSError, zipfile.BadZipFile, ElementTree.ParseError) as error:
        raise ValueError("엑셀 파일을 읽지 못했습니다.") from error

    for rows in candidates:
        try:
            find_header(rows)
            return rows
        except ValueError:
            continue
    raise ValueError("필요한 노선·정류소 열이 있는 워크시트를 찾지 못했습니다.")


def read_delimited_rows(path: Path) -> list[list[str]]:
    raw = path.read_bytes()
    if len(raw) > 100 * 1024 * 1024:
        raise ValueError("입력 파일이 100MB 안전 한도를 넘었습니다.")
    try:
        text = raw.decode("utf-8-sig")
    except UnicodeDecodeError:
        try:
            text = raw.decode("cp949")
        except UnicodeDecodeError as error:
            raise ValueError("CSV 인코딩은 UTF-8 또는 CP949여야 합니다.") from error
    sample = text[:8192]
    try:
        dialect = csv.Sniffer().sniff(sample, delimiters=",\t;")
    except csv.Error:
        dialect = csv.excel
    return list(csv.reader(text.splitlines(), dialect))


def read_rows(path: Path) -> list[list[str]]:
    if not path.is_file():
        raise ValueError(f"입력 파일이 없습니다: {path}")
    suffix = path.suffix.lower()
    if suffix == ".xlsx":
        return read_xlsx_rows(path)
    if suffix in (".csv", ".tsv", ".txt"):
        return read_delimited_rows(path)
    raise ValueError("입력 파일은 .xlsx, .csv, .tsv 중 하나여야 합니다.")


def find_header(rows: list[list[str]]) -> tuple[int, dict[str, int]]:
    for row_index, row in enumerate(rows[:30]):
        normalized = [normalized_header(cell) for cell in row]
        mapping: dict[str, int] = {}
        for field in REQUIRED_FIELDS:
            matches = [index for index, value in enumerate(normalized)
                       if value in NORMALIZED_ALIASES[field]]
            if len(matches) == 1:
                mapping[field] = matches[0]
        if len(mapping) == len(REQUIRED_FIELDS):
            return row_index, mapping
    raise ValueError("필요한 헤더(노선 ID·노선명·순번·정류소 ID·정류소명·X/Y좌표)를 찾지 못했습니다.")


def text_field(value: object, label: str) -> str:
    result = str(value or "").strip()
    if not result:
        raise ValueError(f"{label}이(가) 비어 있습니다.")
    return result


def integer_field(value: object, label: str) -> int:
    try:
        number = float(str(value).strip())
    except (TypeError, ValueError) as error:
        raise ValueError(f"{label}이(가) 정수가 아닙니다.") from error
    if not math.isfinite(number) or not number.is_integer() or number < 0:
        raise ValueError(f"{label}이(가) 0 이상 정수가 아닙니다.")
    return int(number)


def coordinate_field(value: object, label: str, bound: float) -> float:
    try:
        number = float(str(value).strip())
    except (TypeError, ValueError) as error:
        raise ValueError(f"{label}이(가) 숫자가 아닙니다.") from error
    if not math.isfinite(number) or abs(number) > bound:
        raise ValueError(f"{label}이(가) 좌표 범위를 벗어났습니다.")
    return number


def stable_id(prefix: str, source_id: str) -> str:
    cleaned = re.sub(r"[^0-9A-Za-z_.:-]+", "_", source_id.strip())
    if not cleaned:
        raise ValueError("공식 ID를 NightWay ID로 변환할 수 없습니다.")
    return prefix + cleaned


def build_snapshot(rows: list[list[str]], fare: int, source_date: str,
                   route_pattern: str = r"^N\d{2}$",
                   source_url: str = OFFICIAL_SOURCE_URL) -> dict:
    if type(fare) is not int or fare < 0:
        raise ValueError("요금은 0 이상 정수여야 합니다.")
    try:
        parsed_source_date = datetime.strptime(source_date, "%Y-%m-%d").date().isoformat()
    except (TypeError, ValueError) as error:
        raise ValueError("출처 기준일은 YYYY-MM-DD 형식여야 합니다.") from error
    try:
        selector = re.compile(route_pattern, re.IGNORECASE)
    except re.error as error:
        raise ValueError("노선 선택 정규식이 잘못되었습니다.") from error

    header_index, columns = find_header(rows)
    routes: dict[str, dict] = {}
    stops_by_route: dict[str, list[tuple[int, dict]]] = defaultdict(list)
    canonical_stops: dict[str, dict] = {}
    seen_sequences: dict[str, set[int]] = defaultdict(set)

    for sheet_row, row in enumerate(rows[header_index + 1:], start=header_index + 2):
        def cell(field: str) -> str:
            index = columns[field]
            return row[index] if index < len(row) else ""

        route_name = str(cell("route_name") or "").strip()
        if not route_name or not selector.fullmatch(route_name):
            continue
        try:
            source_route_id = text_field(cell("route_id"), "노선 ID")
            source_stop_id = text_field(cell("stop_id"), "정류소 ID")
            sequence = integer_field(cell("sequence"), "순번")
            stop_name = text_field(cell("stop_name"), "정류소명")
            lng = coordinate_field(cell("lng"), "X좌표", 180)
            lat = coordinate_field(cell("lat"), "Y좌표", 90)
        except ValueError as error:
            raise ValueError(f"{sheet_row}행: {error}") from error

        route_id = stable_id("SEOUL_ROUTE_", source_route_id)
        stop_id = stable_id("SEOUL_STOP_", source_stop_id)
        existing_route = routes.get(route_id)
        if existing_route and existing_route["name"] != route_name:
            raise ValueError(f"{sheet_row}행: 같은 노선 ID의 노선명이 다릅니다.")
        routes.setdefault(route_id, {
            "id": route_id,
            "name": route_name,
            "officialRouteId": source_route_id,
        })
        if sequence in seen_sequences[route_id]:
            raise ValueError(f"{sheet_row}행: {route_name} 노선의 순번 {sequence}이(가) 중복됩니다.")
        seen_sequences[route_id].add(sequence)

        stop = canonical_stops.get(stop_id)
        if stop:
            if (stop["name"] != stop_name or abs(stop["lat"] - lat) > 1e-5
                    or abs(stop["lng"] - lng) > 1e-5):
                raise ValueError(f"{sheet_row}행: 같은 정류소 ID의 이름 또는 좌표가 다릅니다.")
        else:
            stop = {
                "id": stop_id,
                "name": stop_name,
                "lat": lat,
                "lng": lng,
                "officialStopId": source_stop_id,
            }
            canonical_stops[stop_id] = stop
        stops_by_route[route_id].append((sequence, {**stop, "sequence": sequence}))

    if not routes:
        raise ValueError("선택 정규식에 맞는 노선이 없습니다.")
    output_routes = []
    for route_id, route in sorted(routes.items(), key=lambda item: (item[1]["name"], item[0])):
        stops = [stop for _, stop in sorted(stops_by_route[route_id], key=lambda item: item[0])]
        if len(stops) < 2:
            raise ValueError(f"{route['name']} 노선의 정류소가 2개 미만입니다.")
        output_routes.append({**route, "stops": stops})

    snapshot = {
        "schemaVersion": 2,
        "source": "Seoul Metropolitan Government route-stop snapshot",
        "sourceUrl": text_field(source_url, "출처 URL"),
        "sourceDate": parsed_source_date,
        "importedAt": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "model": "official-route-stops",
        "fare": fare,
        "fareNote": "사용자가 별도로 확인해 입력한 설정 요금",
        "routes": output_routes,
        "note": "공식 노선별 정류소 순서·좌표. 개별 운행 시간·실시간 도착은 포함하지 않음.",
    }
    return validate_bus(snapshot)


def save_snapshot(snapshot: dict, destination: Path, replace: bool = False) -> None:
    destination = destination.resolve()
    if destination.exists() and not replace:
        raise ValueError("출력 파일이 이미 있습니다. 교체하려면 --replace를 사용하세요.")
    destination.parent.mkdir(parents=True, exist_ok=True)
    temporary = destination.with_name(f".{destination.name}.{uuid.uuid4().hex}.tmp")
    try:
        with temporary.open("x", encoding="utf-8", newline="\n") as output:
            json.dump(snapshot, output, ensure_ascii=False, indent=2)
            output.write("\n")
            output.flush()
        temporary.replace(destination)
    finally:
        if temporary.exists():
            temporary.unlink()


def import_file(source: Path, destination: Path, fare: int, source_date: str,
                route_pattern: str, source_url: str, replace: bool = False) -> dict:
    snapshot = build_snapshot(read_rows(source), fare, source_date, route_pattern, source_url)
    save_snapshot(snapshot, destination, replace)
    return snapshot


def main() -> int:
    parser = argparse.ArgumentParser(description="서울시 공식 노선별 정류소 XLSX/CSV를 NightWay JSON으로 변환")
    parser.add_argument("input", type=Path, help="서울 데이터 허브에서 받은 XLSX 또는 CSV")
    parser.add_argument("--output", type=Path, default=Path("data/nightbus_official.json"))
    parser.add_argument("--fare", type=int, required=True, help="별도로 확인한 승차 요금(원)")
    parser.add_argument("--source-date", required=True, help="공식 파일 기준일 YYYY-MM-DD")
    parser.add_argument("--route-pattern", default=r"^N\d{2}$", help="노선명 전체 일치 정규식")
    parser.add_argument("--source-url", default=OFFICIAL_SOURCE_URL)
    parser.add_argument("--replace", action="store_true", help="기존 출력을 원자적으로 교체")
    args = parser.parse_args()
    try:
        snapshot = import_file(args.input, args.output, args.fare, args.source_date,
                               args.route_pattern, args.source_url, args.replace)
    except (OSError, ValueError) as error:
        parser.exit(1, f"오류: {error}\n")
    stop_count = sum(len(route["stops"]) for route in snapshot["routes"])
    print(f"공식 노선 스냅샷 저장: {args.output} | 노선 {len(snapshot['routes'])}개 | 정차 {stop_count}건")
    print("현재 시연 data/nightbus.json은 변경하지 않았습니다.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
