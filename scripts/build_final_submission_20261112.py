from __future__ import annotations

from pathlib import Path

from docx import Document
from docx.enum.table import WD_CELL_VERTICAL_ALIGNMENT, WD_ROW_HEIGHT_RULE, WD_TABLE_ALIGNMENT
from docx.enum.text import WD_ALIGN_PARAGRAPH, WD_BREAK
from docx.oxml import OxmlElement
from docx.oxml.ns import qn
from docx.shared import Cm, Inches, Pt, RGBColor
from PIL import Image


ROOT = Path(__file__).resolve().parents[1]
REFERENCE = ROOT / ".doc_work" / "progress_report_20261111" / "reference.docx"
OUTPUT = ROOT.parent / "NightWay_최종개발보고서_20261112.docx"
WORK = ROOT / ".doc_work" / "final_submission_20261112"
DASHBOARD_SOURCE = WORK / "dashboard_current.png"
DASHBOARD_CROP = WORK / "dashboard_core.png"
MAP_IMAGE = ROOT / "output" / "qa" / "nightway_routed_strict_20261025.png"

BLUE = "2F5597"
LIGHT_BLUE = "4472C4"
LIGHT_GRAY = "D9D9D9"
PALE_BLUE = "F4F7FB"
TEXT_GRAY = RGBColor(89, 89, 89)


def set_run_font(run, size=None, bold=None, color=None):
    run.font.name = "Arial"
    fonts = run._element.get_or_add_rPr().get_or_add_rFonts()
    for name in ("ascii", "hAnsi", "eastAsia"):
        fonts.set(qn(f"w:{name}"), "Arial")
    if size is not None:
        run.font.size = Pt(size)
    if bold is not None:
        run.bold = bold
    if color is not None:
        run.font.color.rgb = color


def clear_body(document):
    body = document._element.body
    for child in list(body):
        if child.tag != qn("w:sectPr"):
            body.remove(child)


def set_cell_shading(cell, fill):
    tc_pr = cell._tc.get_or_add_tcPr()
    shd = tc_pr.find(qn("w:shd"))
    if shd is None:
        shd = OxmlElement("w:shd")
        tc_pr.append(shd)
    shd.set(qn("w:fill"), fill)


def set_cell_margins(cell, top=95, start=110, bottom=95, end=110):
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
        element = borders.find(qn(f"w:{edge}"))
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


def configure_styles(document):
    normal = document.styles["Normal"]
    normal.font.name = "Arial"
    normal._element.get_or_add_rPr().get_or_add_rFonts().set(qn("w:eastAsia"), "Arial")
    normal.font.size = Pt(10.5)
    normal.paragraph_format.space_after = Pt(4)
    normal.paragraph_format.line_spacing = 1.1

    title_style_ppr = document.styles["Title"]._element.get_or_add_pPr()
    title_border = title_style_ppr.find(qn("w:pBdr"))
    if title_border is not None:
        title_style_ppr.remove(title_border)


def add_title(document):
    p = document.add_paragraph(style="Title")
    p.paragraph_format.space_after = Pt(4)
    direct_border = p._p.get_or_add_pPr().find(qn("w:pBdr"))
    if direct_border is not None:
        p._p.get_or_add_pPr().remove(direct_border)
    r = p.add_run("NightWay 최종 개발 보고서")
    set_run_font(r, size=27, bold=True, color=RGBColor(0, 0, 0))

    p = document.add_paragraph()
    p.paragraph_format.space_after = Pt(1)
    r = p.add_run("의사결정 대시보드와 실제 도로 경로 검증")
    set_run_font(r, size=14, bold=True, color=RGBColor(68, 114, 196))

    p = document.add_paragraph()
    p.paragraph_format.space_after = Pt(7)
    r = p.add_run("대표 구간  건대입구역에서 일산동구청  |  2026년 11월 12일")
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


def add_body(document, text, size=10.3, after=4, bold=False, color=None, align=None):
    p = document.add_paragraph()
    if align is not None:
        p.alignment = align
    p.paragraph_format.space_after = Pt(after)
    p.paragraph_format.line_spacing = 1.1
    r = p.add_run(text)
    set_run_font(r, size=size, bold=bold, color=color)
    return p


def add_bullet(document, text):
    p = document.add_paragraph()
    p.paragraph_format.left_indent = Cm(0.50)
    p.paragraph_format.first_line_indent = Cm(-0.38)
    p.paragraph_format.space_after = Pt(2.5)
    p.paragraph_format.line_spacing = 1.06
    r = p.add_run(f"•  {text}")
    set_run_font(r, size=10)
    return p


def add_table(document, headers, rows, widths_cm, font_size=9.2, center_columns=None):
    center_columns = set(center_columns or [])
    table = document.add_table(rows=1, cols=len(headers))
    table.alignment = WD_TABLE_ALIGNMENT.CENTER
    table.autofit = False
    set_table_borders(table)

    header = table.rows[0]
    header.height_rule = WD_ROW_HEIGHT_RULE.AT_LEAST
    header.height = Cm(0.68)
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

    for row_index, values in enumerate(rows):
        row = table.add_row()
        row.height_rule = WD_ROW_HEIGHT_RULE.AT_LEAST
        row.height = Cm(0.64)
        for index, text in enumerate(values):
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
    document.add_paragraph().paragraph_format.space_after = Pt(0)
    return table


def add_picture(document, path, width_inches):
    p = document.add_paragraph()
    p.alignment = WD_ALIGN_PARAGRAPH.CENTER
    p.paragraph_format.keep_with_next = True
    p.paragraph_format.space_after = Pt(0)
    p.add_run().add_picture(str(path), width=Inches(width_inches))


def add_caption(document, text):
    p = document.add_paragraph()
    p.alignment = WD_ALIGN_PARAGRAPH.CENTER
    p.paragraph_format.keep_with_next = True
    p.paragraph_format.space_before = Pt(3)
    p.paragraph_format.space_after = Pt(5)
    r = p.add_run(text)
    set_run_font(r, size=9, bold=True, color=TEXT_GRAY)


def add_source(document, text):
    p = document.add_paragraph()
    p.alignment = WD_ALIGN_PARAGRAPH.RIGHT
    p.paragraph_format.space_after = Pt(0)
    r = p.add_run(text)
    set_run_font(r, size=8.3, color=TEXT_GRAY)


def add_page_break(document):
    document.add_paragraph().add_run().add_break(WD_BREAK.PAGE)


def prepare_dashboard_crop():
    WORK.mkdir(parents=True, exist_ok=True)
    with Image.open(DASHBOARD_SOURCE) as image:
        # Keep the summary, three candidates, and the two comparison charts.
        crop = image.crop((70, 70, 1515, 1090))
        crop.save(DASHBOARD_CROP, optimize=True)


def build_report():
    for required in (REFERENCE, DASHBOARD_SOURCE, MAP_IMAGE):
        if not required.exists():
            raise FileNotFoundError(required)
    prepare_dashboard_crop()

    document = Document(REFERENCE)
    clear_body(document)
    configure_styles(document)
    document.core_properties.title = "NightWay 최종 개발 보고서"
    document.core_properties.subject = "중간보고서 이후 구현 개선과 최종 검증 결과"
    document.core_properties.comments = "제출용 최종본 2026년 11월 12일"

    add_title(document)

    add_heading(document, "1 최종 구현 범위")
    add_body(document, "중간보고서 이후 경로 계산 결과를 발표용 대시보드와 실제 도로 검증 흐름으로 연결했다. 최종 화면에서는 후보의 비용과 시간, 교통수단 구성, 알고리즘 탐색량을 함께 비교할 수 있다.")
    add_bullet(document, "Dijkstra A* ALT 결과와 Pareto 후보 3개를 같은 화면에서 비교한다.")
    add_bullet(document, "실제 도로 캐시를 왕복 12개 구간으로 확대하고 정방향과 역방향을 검증했다.")
    add_bullet(document, "실제 도로 역방향 도로 대기시간 버스요금 프리셋과 발표 모드를 추가했다.")

    add_heading(document, "2 중간보고서 이후 개선 사항")
    add_table(
        document,
        ["항목", "중간보고서", "최종 결과"],
        [
            ["결과 화면", "후보 표와 지도 중심", "후보 카드 시간 막대 Pareto 차트 탐색량 표시"],
            ["실제 도로", "단방향 6개 구간", "왕복 12개 구간과 역방향 시연"],
            ["발표 기능", "수동 입력과 개별 실행", "검증 프리셋 4개와 전체 폭 발표 모드"],
            ["자동 검증", "Python 124개 JS 102개", "Python 131개 JS 114개 C++ 전체 통과"],
        ],
        [3.0, 5.5, 7.9],
        font_size=8.9,
        center_columns={0},
    )

    add_heading(document, "3 대표 실행 결과", before=5)
    add_table(
        document,
        ["선택 기준", "경로 구성", "비용", "시간"],
        [
            ["비용 우선", "도보 버스 택시", "25,647원", "85분"],
            ["균형 선택", "도보 따릉이 도보 버스 택시", "26,647원", "80분"],
            ["시간 우선", "택시 직행", "37,447원", "39분"],
        ],
        [2.7, 7.7, 3.0, 3.0],
        font_size=9.0,
        center_columns={0, 2, 3},
    )
    add_body(document, "세 후보는 비용과 시간에서 서로 다른 장점이 있어 함께 제시된다.", size=9.8, after=0, bold=True, color=RGBColor(47, 85, 151))

    add_page_break(document)
    add_heading(document, "4 의사결정 대시보드")
    add_body(document, "발표 모드에서는 입력 영역을 숨기고 같은 결과 JSON으로 후보 카드와 그래프를 그린다. 화면별 숫자가 따로 계산되지 않아 표와 시각화가 일치한다.")
    add_picture(document, DASHBOARD_CROP, 6.35)
    add_caption(document, "화면 1  비용 시간 교통수단 구성과 알고리즘 탐색량 비교")
    add_heading(document, "발표에서 설명할 핵심", level=2)
    add_bullet(document, "비용 우선 후보는 25,647원이며 시간 우선 후보는 39분이다.")
    add_bullet(document, "균형 후보는 최저가보다 1,000원을 더 내고 5분을 줄인다.")
    add_bullet(document, "알고리즘별 확장 라벨 수를 함께 보여 탐색 결과와 계산 과정을 분리해 설명한다.")

    add_page_break(document)
    add_heading(document, "5 실제 도로 적용과 왕복 검증")
    add_body(document, "도보 따릉이 택시 구간은 OSRM으로 계산한 도로 형상과 거리 시간을 캐시에 저장해 사용한다. 버스 구간은 아직 시연용 직선 연결이며 공식 노선 형상이 아니다.")
    add_picture(document, MAP_IMAGE, 6.25)
    add_caption(document, "화면 2  실제 도로 구간과 시연용 버스 연결을 함께 표시한 지도")

    add_heading(document, "왕복 결과", level=2, before=4)
    add_table(
        document,
        ["방향", "택시 도로 거리", "시간", "비용"],
        [
            ["건대입구역에서 일산동구청", "36.8377km", "39분", "37,447원"],
            ["일산동구청에서 건대입구역", "39.2671km", "39분", "39,657원"],
        ],
        [6.2, 4.0, 2.6, 3.6],
        font_size=9.0,
        center_columns={1, 2, 3},
    )
    add_body(document, "방향별 거리 차이는 도로 진입 경로와 진행 방향이 OSRM 결과에 반영된 것이다.", size=9.4, after=3)

    add_heading(document, "검증과 현재 한계", level=2, before=4)
    add_table(
        document,
        ["검증", "결과"],
        [
            ["자동 테스트", "C++ 전체 통과 Python 131개 JavaScript 114개 통과"],
            ["실제 도로", "왕복 캐시 12개 구간 미검증 이동 간선 2,630개 제외"],
            ["버스와 시간표", "시연용 연결과 20분 간격 가상 운행표"],
            ["서비스 적용 전 보완", "공식 버스 노선 운행표 운임과 실시간 교통 연결"],
        ],
        [4.1, 12.3],
        font_size=8.8,
        center_columns={0},
    )
    add_source(document, "도로 경로 OSRM  |  배경지도 OpenStreetMap contributors")

    OUTPUT.parent.mkdir(parents=True, exist_ok=True)
    document.save(OUTPUT)
    print(OUTPUT)


if __name__ == "__main__":
    build_report()
