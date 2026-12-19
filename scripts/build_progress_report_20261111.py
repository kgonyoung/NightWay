from __future__ import annotations

from pathlib import Path

from docx import Document
from docx.enum.table import WD_CELL_VERTICAL_ALIGNMENT, WD_ROW_HEIGHT_RULE, WD_TABLE_ALIGNMENT
from docx.enum.text import WD_ALIGN_PARAGRAPH, WD_BREAK
from docx.oxml import OxmlElement
from docx.oxml.ns import qn
from docx.shared import Cm, Inches, Pt, RGBColor


ROOT = Path(__file__).resolve().parents[1]
REFERENCE = ROOT / ".doc_work" / "progress_report_20261111" / "reference.docx"
OUTPUT = ROOT / "output" / "NightWay_개발진행보고서_20261111.docx"
DASHBOARD_IMAGE = ROOT / "output" / "qa" / "nightway_decision_dashboard_20261110.png"
MAP_IMAGE = ROOT / "output" / "qa" / "nightway_routed_strict_20261025.png"
PARETO_IMAGE = ROOT / "output" / "qa" / "nightway_routed_strict_pareto_20261025.png"

BLUE = "2F5597"
LIGHT_BLUE = "4472C4"
LIGHT_GRAY = "D9D9D9"
PALE_BLUE = "F4F7FB"
TEXT_GRAY = RGBColor(89, 89, 89)


def set_run_font(run, size=None, bold=None, color=None, italic=None):
    run.font.name = "Arial"
    run._element.get_or_add_rPr().get_or_add_rFonts().set(qn("w:ascii"), "Arial")
    run._element.get_or_add_rPr().get_or_add_rFonts().set(qn("w:hAnsi"), "Arial")
    run._element.get_or_add_rPr().get_or_add_rFonts().set(qn("w:eastAsia"), "Arial")
    if size is not None:
        run.font.size = Pt(size)
    if bold is not None:
        run.bold = bold
    if color is not None:
        run.font.color.rgb = color
    if italic is not None:
        run.italic = italic


def clear_body(document):
    body = document._element.body
    for child in list(body):
        if child.tag != qn("w:sectPr"):
            body.remove(child)


def add_bottom_border(paragraph, color=LIGHT_BLUE, size="8"):
    p_pr = paragraph._p.get_or_add_pPr()
    p_bdr = p_pr.find(qn("w:pBdr"))
    if p_bdr is None:
        p_bdr = OxmlElement("w:pBdr")
        p_pr.append(p_bdr)
    bottom = OxmlElement("w:bottom")
    bottom.set(qn("w:val"), "single")
    bottom.set(qn("w:sz"), size)
    bottom.set(qn("w:space"), "5")
    bottom.set(qn("w:color"), color)
    p_bdr.append(bottom)


def set_repeat_table_header(row):
    tr_pr = row._tr.get_or_add_trPr()
    tbl_header = OxmlElement("w:tblHeader")
    tbl_header.set(qn("w:val"), "true")
    tr_pr.append(tbl_header)


def set_cell_shading(cell, fill):
    tc_pr = cell._tc.get_or_add_tcPr()
    shd = tc_pr.find(qn("w:shd"))
    if shd is None:
        shd = OxmlElement("w:shd")
        tc_pr.append(shd)
    shd.set(qn("w:fill"), fill)


def set_cell_margins(cell, top=90, start=105, bottom=90, end=105):
    tc_pr = cell._tc.get_or_add_tcPr()
    tc_mar = tc_pr.first_child_found_in("w:tcMar")
    if tc_mar is None:
        tc_mar = OxmlElement("w:tcMar")
        tc_pr.append(tc_mar)
    for name, value in (("top", top), ("start", start), ("bottom", bottom), ("end", end)):
        node = tc_mar.find(qn(f"w:{name}"))
        if node is None:
            node = OxmlElement(f"w:{name}")
            tc_mar.append(node)
        node.set(qn("w:w"), str(value))
        node.set(qn("w:type"), "dxa")


def set_table_borders(table, color=LIGHT_GRAY, size="6"):
    tbl_pr = table._tbl.tblPr
    borders = tbl_pr.find(qn("w:tblBorders"))
    if borders is None:
        borders = OxmlElement("w:tblBorders")
        tbl_pr.append(borders)
    for edge in ("top", "left", "bottom", "right", "insideH", "insideV"):
        tag = qn(f"w:{edge}")
        element = borders.find(tag)
        if element is None:
            element = OxmlElement(f"w:{edge}")
            borders.append(element)
        element.set(qn("w:val"), "single")
        element.set(qn("w:sz"), size)
        element.set(qn("w:color"), color)


def set_cell_width(cell, width_cm):
    cell.width = Cm(width_cm)
    tc_pr = cell._tc.get_or_add_tcPr()
    tc_w = tc_pr.find(qn("w:tcW"))
    if tc_w is None:
        tc_w = OxmlElement("w:tcW")
        tc_pr.append(tc_w)
    tc_w.set(qn("w:w"), str(int(Cm(width_cm).twips)))
    tc_w.set(qn("w:type"), "dxa")


def add_title(document, title, subtitle, metadata):
    p = document.add_paragraph(style="Title")
    p.paragraph_format.space_after = Pt(3)
    r = p.add_run(title)
    set_run_font(r, size=27, bold=True, color=RGBColor(0, 0, 0))
    add_bottom_border(p)

    p = document.add_paragraph()
    p.paragraph_format.space_after = Pt(1)
    r = p.add_run(subtitle)
    set_run_font(r, size=14, bold=True, color=RGBColor(68, 114, 196))

    p = document.add_paragraph()
    p.paragraph_format.space_after = Pt(7)
    r = p.add_run(metadata)
    set_run_font(r, size=9.5, color=TEXT_GRAY)


def add_heading(document, text, level=1, before=None, after=None):
    p = document.add_paragraph(style="Heading 1" if level == 1 else "Heading 2")
    p.paragraph_format.keep_with_next = True
    p.paragraph_format.space_before = Pt(before if before is not None else (7 if level == 1 else 6))
    p.paragraph_format.space_after = Pt(after if after is not None else (5 if level == 1 else 3))
    r = p.add_run(text)
    set_run_font(
        r,
        size=18 if level == 1 else 13.5,
        bold=True,
        color=RGBColor(47, 85, 151) if level == 1 else RGBColor(68, 114, 196),
    )
    return p


def add_body(document, text, size=10.5, after=4, bold=False, color=None, align=None):
    p = document.add_paragraph()
    if align is not None:
        p.alignment = align
    p.paragraph_format.space_after = Pt(after)
    p.paragraph_format.line_spacing = 1.12
    r = p.add_run(text)
    set_run_font(r, size=size, bold=bold, color=color)
    return p


def add_bullet(document, text):
    p = document.add_paragraph()
    p.paragraph_format.left_indent = Cm(0.50)
    p.paragraph_format.first_line_indent = Cm(-0.38)
    p.paragraph_format.space_after = Pt(2.5)
    p.paragraph_format.line_spacing = 1.08
    r = p.add_run(f"•  {text}")
    set_run_font(r, size=10)
    return p


def add_numbered(document, number, text):
    p = document.add_paragraph()
    p.paragraph_format.left_indent = Cm(0.50)
    p.paragraph_format.first_line_indent = Cm(-0.38)
    p.paragraph_format.space_after = Pt(2.5)
    p.paragraph_format.line_spacing = 1.08
    r = p.add_run(f"{number}.  {text}")
    set_run_font(r, size=10)
    return p


def add_table(document, headers, rows, widths_cm, font_size=9.4, center_columns=None):
    center_columns = set(center_columns or [])
    table = document.add_table(rows=1, cols=len(headers))
    table.alignment = WD_TABLE_ALIGNMENT.CENTER
    table.autofit = False
    set_table_borders(table)

    header = table.rows[0]
    header.height_rule = WD_ROW_HEIGHT_RULE.AT_LEAST
    header.height = Cm(0.66)
    set_repeat_table_header(header)
    for index, text in enumerate(headers):
        cell = header.cells[index]
        set_cell_width(cell, widths_cm[index])
        set_cell_shading(cell, BLUE)
        set_cell_margins(cell)
        cell.vertical_alignment = WD_CELL_VERTICAL_ALIGNMENT.CENTER
        p = cell.paragraphs[0]
        p.alignment = WD_ALIGN_PARAGRAPH.CENTER
        p.paragraph_format.space_after = Pt(0)
        r = p.add_run(text)
        set_run_font(r, size=font_size, bold=True, color=RGBColor(255, 255, 255))

    for row_index, row_data in enumerate(rows):
        row = table.add_row()
        row.height_rule = WD_ROW_HEIGHT_RULE.AT_LEAST
        row.height = Cm(0.62)
        for index, text in enumerate(row_data):
            cell = row.cells[index]
            set_cell_width(cell, widths_cm[index])
            set_cell_margins(cell)
            cell.vertical_alignment = WD_CELL_VERTICAL_ALIGNMENT.CENTER
            if row_index % 2 == 1:
                set_cell_shading(cell, PALE_BLUE)
            p = cell.paragraphs[0]
            p.alignment = WD_ALIGN_PARAGRAPH.CENTER if index in center_columns else WD_ALIGN_PARAGRAPH.LEFT
            p.paragraph_format.space_after = Pt(0)
            p.paragraph_format.line_spacing = 1.02
            r = p.add_run(str(text))
            set_run_font(r, size=font_size)
    return table


def add_picture(document, path, width_inches):
    p = document.add_paragraph()
    p.alignment = WD_ALIGN_PARAGRAPH.CENTER
    p.paragraph_format.keep_with_next = True
    p.paragraph_format.space_after = Pt(0)
    p.add_run().add_picture(str(path), width=Inches(width_inches))
    return p


def add_caption(document, text):
    p = document.add_paragraph()
    p.alignment = WD_ALIGN_PARAGRAPH.CENTER
    p.paragraph_format.keep_with_next = True
    p.paragraph_format.space_before = Pt(3)
    p.paragraph_format.space_after = Pt(5)
    r = p.add_run(text)
    set_run_font(r, size=9, bold=True, color=TEXT_GRAY)
    return p


def add_source(document, text):
    p = document.add_paragraph()
    p.alignment = WD_ALIGN_PARAGRAPH.RIGHT
    p.paragraph_format.space_after = Pt(0)
    r = p.add_run(text)
    set_run_font(r, size=8.5, color=TEXT_GRAY)
    return p


def add_page_break(document):
    document.add_paragraph().add_run().add_break(WD_BREAK.PAGE)


def configure_styles(document):
    normal = document.styles["Normal"]
    normal.font.name = "Arial"
    normal._element.get_or_add_rPr().get_or_add_rFonts().set(qn("w:eastAsia"), "Arial")
    normal.font.size = Pt(10.5)
    normal.paragraph_format.space_after = Pt(4)
    normal.paragraph_format.line_spacing = 1.12


def build_report():
    for required in (REFERENCE, DASHBOARD_IMAGE, MAP_IMAGE, PARETO_IMAGE):
        if not required.exists():
            raise FileNotFoundError(required)

    OUTPUT.parent.mkdir(parents=True, exist_ok=True)
    document = Document(REFERENCE)
    clear_body(document)
    configure_styles(document)

    document.core_properties.title = "NightWay 개발진행 보고서"
    document.core_properties.subject = "의사결정 대시보드와 실제 도로 경로 검증 진행 상황"
    document.core_properties.comments = "2026년 11월 11일 개발진행 보고"

    add_title(
        document,
        "NightWay 개발진행 보고서",
        "의사결정 대시보드와 실제 도로 경로 검증",
        "대표 구간: 건대입구역 → 일산동구청  |  2026. 11. 11.",
    )

    add_heading(document, "1 이번 단계에서 완성한 범위")
    add_body(
        document,
        "경로 계산 결과를 표로만 보여 주던 웹 화면을 발표용 의사결정 대시보드로 확장했다. 사용자는 후보별 비용과 시간, 교통수단 구성, 알고리즘 탐색량, 실제 도로 적용 범위를 한 화면에서 비교할 수 있다.",
    )
    add_bullet(document, "Pareto 후보를 비용 우선, 균형 선택, 시간 우선으로 구분하고 교통수단별 소요시간 막대와 비용-시간 산점도를 추가했다.")
    add_bullet(document, "실제 도로, 대기시간, 버스 요금의 검증 저장 결과를 즉시 불러오는 세 가지 발표 프리셋과 전체 폭 발표 모드를 구현했다.")
    add_bullet(document, "검증된 도로 캐시, 엄격 모드, 제외된 미검증 간선, 시연 버스 여부를 데이터 신뢰도 영역에 함께 표시했다.")

    add_heading(document, "구현 결과 요약", level=2)
    add_table(
        document,
        ["항목", "현재 결과"],
        [
            ["탐색 알고리즘", "Dijkstra·A*·ALT 비용 및 시간 비교, Pareto 후보 탐색"],
            ["웹 시각화", "후보 카드·시간 막대·Pareto 산점도·탐색량 막대·신뢰도 표시"],
            ["발표 기능", "검증 프리셋 3개, 발표 모드, 저장 결과 재시각화"],
            ["실제 도로", "도보 3·따릉이 1·택시 2 구간, 미검증 간선 2,634개 제외"],
            ["회귀 검증", "C++ 전체 통과·Python 127개·JavaScript 110개 통과"],
        ],
        [5.6, 10.8],
        font_size=9.2,
        center_columns={1},
    )

    add_heading(document, "2 대표 실행 결과", before=7)
    add_body(document, "조건: 건대입구역 출발, 일산동구청 도착, 예산 40,000원, 최대 도보 30분.", size=9.5, after=3)
    add_table(
        document,
        ["선택 기준", "경로 구성", "비용", "시간"],
        [
            ["비용 우선", "도보 → 버스 → 택시", "25,647원", "85분"],
            ["균형 선택", "도보 → 따릉이 → 도보 → 버스 → 택시", "26,647원", "80분"],
            ["시간 우선", "택시 직행", "37,448원", "39분"],
        ],
        [2.7, 7.7, 3.0, 3.0],
        font_size=9.1,
        center_columns={0, 2, 3},
    )
    add_body(
        document,
        "후보 2는 후보 1보다 1,000원을 더 내고 5분을 줄이며, 후보 3은 39분으로 가장 빠르다.",
        size=10,
        after=0,
        bold=True,
        color=RGBColor(47, 85, 151),
    )

    add_page_break(document)
    add_heading(document, "3 발표용 의사결정 대시보드")
    add_body(
        document,
        "발표 모드에서는 입력 패널을 숨기고 결과를 전체 폭으로 보여 준다. 화면의 숫자와 그래프는 같은 결과 JSON을 사용하므로 후보 카드, 표, 차트 사이의 값이 일치한다.",
    )
    add_picture(document, DASHBOARD_IMAGE, 6.42)
    add_caption(document, "화면 1  비용·시간·알고리즘·데이터 신뢰도를 한 화면에 묶은 발표 모드")
    add_heading(document, "화면에서 설명할 순서", level=2)
    add_bullet(document, "위쪽 후보 카드에서 최저 비용 25,647원, 균형 선택 80분, 최단시간 39분의 차이를 먼저 비교한다.")
    add_bullet(document, "시간 구성 막대와 Pareto 산점도로 비용을 더 낼 때 실제로 몇 분이 줄어드는지 설명한다.")
    add_bullet(document, "하단 알고리즘 탐색량과 데이터 신뢰도에서 계산 과정과 실제 도로 적용 범위를 함께 확인한다.")

    add_heading(document, "발표 프리셋", level=2, before=6)
    add_table(
        document,
        ["프리셋", "확인 내용", "발표 포인트"],
        [
            ["실제 도로", "도로 캐시와 엄격 모드", "탐색 값과 지도 경로선의 일치"],
            ["대기시간", "23시 50분 출발과 버스 대기", "출발시각에 따른 후보 변화"],
            ["버스 요금", "같은 노선 연속 탑승 1회 과금", "상태 기반 요금 계산"],
        ],
        [3.0, 6.1, 7.3],
        font_size=9.0,
        center_columns={0},
    )

    add_page_break(document)
    add_heading(document, "4 실제 도로 경로와 지도 시각화")
    add_body(
        document,
        "대표 후보의 도보와 택시 구간은 OSRM에서 검증한 도로 형상을 사용한다. 지도, 탐색 거리와 시간, 택시 요금은 같은 캐시를 참조한다.",
    )
    add_picture(document, MAP_IMAGE, 6.38)
    add_caption(document, "화면 2  OpenStreetMap 배경 위 실제 도로 구간과 시연 버스 구간")
    add_heading(document, "현재 확인된 적용 범위", level=2)
    add_bullet(document, "도보 1.515km·21분과 택시 21.5012km·24분 구간은 실제 도로 모양을 따라 표시된다.")
    add_bullet(document, "대표 그래프에는 도보 3개, 따릉이 1개, 택시 2개의 실제 도로 구간이 연결돼 있다.")
    add_bullet(document, "파란 버스 구간은 아직 시연용 연결이며 실제 노선 형상이나 공식 운행표를 뜻하지 않는다.")
    add_source(document, "경로 데이터: OSRM  |  지도: © OpenStreetMap contributors")

    add_page_break(document)
    add_heading(document, "5 비용과 시간의 선택지")
    add_body(
        document,
        "세 후보는 비용 또는 시간에서 서로 다른 장점이 있어 Pareto 후보로 함께 남는다. 산점도는 선택 기준에 따른 교환 관계를 한눈에 보여 준다.",
    )
    add_picture(document, PARETO_IMAGE, 5.72)
    add_caption(document, "화면 3  실제 도로 결과를 반영한 비용-시간 Pareto 후보")
    add_body(
        document,
        "후보 1은 가장 저렴하고, 후보 2는 1,000원을 추가해 5분을 줄인다. 후보 3은 비용이 높지만 후보 1보다 46분 빠르다.",
        size=9.7,
    )

    add_heading(document, "6 알고리즘과 검증 결과")
    add_table(
        document,
        ["검증 항목", "결과", "확인 의미"],
        [
            ["그래프 규모", "노드 93·간선 2,777", "다중 교통수단 통합 그래프"],
            ["알고리즘 비교", "5개 결과", "Dijkstra·A*·ALT 비용/시간 비교"],
            ["Python", "127개 통과", "API·결과 검증·시각화 포함"],
            ["JavaScript", "110개 통과", "UI 렌더·지도 전환·자동완성 포함"],
            ["C++", "전체 통과", "새 빌드와 핵심 탐색 회귀 검사"],
        ],
        [4.0, 3.0, 9.4],
        font_size=8.9,
        center_columns={0, 1},
    )
    add_body(
        document,
        "단일 실행시간만으로 알고리즘의 일반적인 속도 우위를 주장하지 않고, 정확성 일치와 확장 라벨 수를 함께 기록한다.",
        size=9.3,
        after=0,
        bold=True,
        color=RGBColor(47, 85, 151),
    )

    add_page_break(document)
    add_heading(document, "7 현재 한계와 다음 개발 계획")
    add_body(
        document,
        "핵심 탐색과 발표 화면은 연결됐지만 실제 서비스 수준으로 확대하려면 버스 데이터와 도로 캐시 범위를 보강해야 한다.",
    )
    add_table(
        document,
        ["구분", "현재 상태", "다음 작업"],
        [
            ["버스", "시연 연결과 가상 운행표", "공식 노선 형상·운행 자료 연결"],
            ["실제 도로", "대표 6개 이동 구간", "전체 도보·따릉이·택시 연결로 확대"],
            ["교통 상황", "실시간 정보 미반영", "출발시각별 반복 실험과 응답시간 자동 측정"],
            ["요금", "설정 요금과 기본 탑승 상태", "공식 운임·환승 할인 적용 범위 확정"],
        ],
        [3.0, 5.8, 7.6],
        font_size=9.1,
        center_columns={0},
    )

    add_heading(document, "8 다음 단계 일정", before=10)
    add_numbered(document, 1, "공식 버스 노선 형상과 운행 자료를 연결해 시연 직선을 교체한다.")
    add_numbered(document, 2, "실제 도로 캐시 생성과 검증을 전체 이동 연결로 확대한다.")
    add_numbered(document, 3, "출발시각별 결과, 웹 전체 응답시간, 알고리즘 탐색량을 같은 실험표로 자동 수집한다.")
    add_numbered(document, 4, "최종 발표용 프리셋과 보고 수치를 고정하고 재현 절차를 문서화한다.")

    add_heading(document, "9 발표 진행 순서", before=10)
    add_numbered(document, 1, "실제 도로 프리셋으로 세 후보와 데이터 신뢰도 영역을 설명한다.")
    add_numbered(document, 2, "대기시간 프리셋으로 출발시각과 버스 대기가 결과에 미치는 영향을 보여 준다.")
    add_numbered(document, 3, "버스 요금 프리셋으로 같은 노선의 연속 탑승이 한 번만 과금되는지 확인한다.")
    add_numbered(document, 4, "지도 시각화를 열어 탐색 값과 실제 도로 경로선이 같은 캐시를 사용함을 마무리로 확인한다.")

    add_body(
        document,
        "현재 단계에서는 계산 결과, 화면 시각화, 검증 저장 결과가 한 흐름으로 연결돼 발표 시연을 재현할 수 있다.",
        size=10.2,
        after=0,
        bold=True,
        color=RGBColor(47, 85, 151),
    )

    document.save(OUTPUT)
    print(OUTPUT)


if __name__ == "__main__":
    build_report()
