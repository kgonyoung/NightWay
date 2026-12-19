from pathlib import Path

from docx import Document
from docx.enum.section import WD_SECTION
from docx.enum.style import WD_STYLE_TYPE
from docx.enum.table import WD_CELL_VERTICAL_ALIGNMENT, WD_ROW_HEIGHT_RULE, WD_TABLE_ALIGNMENT
from docx.enum.text import WD_ALIGN_PARAGRAPH, WD_BREAK, WD_LINE_SPACING
from docx.oxml import OxmlElement
from docx.oxml.ns import qn
from docx.shared import Cm, Inches, Pt, RGBColor


ROOT = Path(__file__).resolve().parents[1]
OUTPUT = ROOT / "output" / "NightWay_개발진척보고서_20261110.docx"
MAP_IMAGE = ROOT / "output" / "qa" / "nightway_routed_strict_20261025.png"
PARETO_IMAGE = ROOT / "output" / "qa" / "nightway_routed_strict_pareto_20261025.png"
DASHBOARD_IMAGE = ROOT / "output" / "qa" / "nightway_decision_dashboard_20261110.png"

BLUE = "2F5597"
LIGHT_BLUE = "4472C4"
PALE_BLUE = "D9EAF7"
LIGHT_GRAY = "E7E6E6"
TEXT_GRAY = RGBColor(89, 89, 89)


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


def set_cell_margins(cell, top=90, start=100, bottom=90, end=100):
    tc = cell._tc
    tc_pr = tc.get_or_add_tcPr()
    tc_mar = tc_pr.first_child_found_in("w:tcMar")
    if tc_mar is None:
        tc_mar = OxmlElement("w:tcMar")
        tc_pr.append(tc_mar)
    for margin_name, margin_value in (("top", top), ("start", start), ("bottom", bottom), ("end", end)):
        node = tc_mar.find(qn(f"w:{margin_name}"))
        if node is None:
            node = OxmlElement(f"w:{margin_name}")
            tc_mar.append(node)
        node.set(qn("w:w"), str(margin_value))
        node.set(qn("w:type"), "dxa")


def set_table_borders(table, color=LIGHT_GRAY, size="6"):
    tbl_pr = table._tbl.tblPr
    borders = tbl_pr.find(qn("w:tblBorders"))
    if borders is None:
        borders = OxmlElement("w:tblBorders")
        tbl_pr.append(borders)
    for edge in ("top", "left", "bottom", "right", "insideH", "insideV"):
        tag = qn(f"w:{edge}")
        border = borders.find(tag)
        if border is None:
            border = OxmlElement(f"w:{edge}")
            borders.append(border)
        border.set(qn("w:val"), "single")
        border.set(qn("w:sz"), size)
        border.set(qn("w:space"), "0")
        border.set(qn("w:color"), color)


def set_run_font(run, size=None, bold=None, color=None):
    run.font.name = "Arial"
    run._element.rPr.rFonts.set(qn("w:ascii"), "Arial")
    run._element.rPr.rFonts.set(qn("w:hAnsi"), "Arial")
    run._element.rPr.rFonts.set(qn("w:eastAsia"), "Malgun Gothic")
    if size is not None:
        run.font.size = Pt(size)
    if bold is not None:
        run.bold = bold
    if color is not None:
        run.font.color.rgb = color
    lang = run._element.rPr.find(qn("w:lang"))
    if lang is None:
        lang = OxmlElement("w:lang")
        run._element.rPr.append(lang)
    lang.set(qn("w:val"), "ko-KR")
    lang.set(qn("w:eastAsia"), "ko-KR")


def remove_existing_body(document):
    body = document._element.body
    for child in list(body):
        if child.tag != qn("w:sectPr"):
            body.remove(child)


def configure_styles(document):
    normal = document.styles["Normal"]
    normal.font.name = "Arial"
    normal._element.rPr.rFonts.set(qn("w:eastAsia"), "Malgun Gothic")
    normal.font.size = Pt(10.5)
    normal.paragraph_format.space_after = Pt(4)
    normal.paragraph_format.line_spacing = 1.12

    title = document.styles["Title"]
    title.font.name = "Arial"
    title._element.rPr.rFonts.set(qn("w:eastAsia"), "Malgun Gothic")
    title.font.size = Pt(27)
    title.font.bold = True
    title.font.color.rgb = RGBColor(0, 0, 0)
    title.paragraph_format.space_after = Pt(8)
    title_p_pr = title._element.get_or_add_pPr()
    title_border = title_p_pr.find(qn("w:pBdr"))
    if title_border is not None:
        title_p_pr.remove(title_border)

    for style_name, size, color in (("Heading 1", 18, "000000"), ("Heading 2", 13.5, "000000")):
        style = document.styles[style_name]
        style.font.name = "Arial"
        style._element.rPr.rFonts.set(qn("w:eastAsia"), "Malgun Gothic")
        style.font.size = Pt(size)
        style.font.bold = True
        style.font.color.rgb = RGBColor.from_string(color)

def add_paragraph(document, text="", *, bold=False, color=None, size=None, align=None, after=4):
    p = document.add_paragraph()
    if align is not None:
        p.alignment = align
    p.paragraph_format.space_after = Pt(after)
    p.paragraph_format.line_spacing = 1.12
    r = p.add_run(text)
    set_run_font(r, size=size, bold=bold, color=color)
    return p


def add_heading(document, text, level=1):
    p = document.add_paragraph()
    p.style = document.styles["Heading 1" if level == 1 else "Heading 2"]
    p.paragraph_format.keep_with_next = True
    p.paragraph_format.space_before = Pt(7 if level == 1 else 6)
    p.paragraph_format.space_after = Pt(5 if level == 1 else 3)
    r = p.add_run(text)
    set_run_font(
        r,
        size=18 if level == 1 else 13.5,
        bold=True,
        color=RGBColor(0, 0, 0),
    )
    return p


def add_bullet(document, text):
    p = document.add_paragraph()
    p.paragraph_format.left_indent = Cm(0.50)
    p.paragraph_format.first_line_indent = Cm(-0.38)
    p.paragraph_format.space_after = Pt(2.5)
    p.paragraph_format.line_spacing = 1.08
    r = p.add_run(f"•  {text}")
    set_run_font(r, size=10.2)
    return p


def add_numbered(document, number, text):
    p = document.add_paragraph()
    p.paragraph_format.left_indent = Cm(0.50)
    p.paragraph_format.first_line_indent = Cm(-0.38)
    p.paragraph_format.space_after = Pt(2.5)
    p.paragraph_format.line_spacing = 1.08
    r = p.add_run(f"{number}.  {text}")
    set_run_font(r, size=10.2)
    return p


def add_table(document, headers, rows, widths=None, font_size=9.4):
    table = document.add_table(rows=1, cols=len(headers))
    table.alignment = WD_TABLE_ALIGNMENT.CENTER
    table.autofit = False
    set_table_borders(table)
    if widths:
        for idx, width in enumerate(widths):
            table.columns[idx].width = Cm(width)

    header = table.rows[0]
    set_repeat_table_header(header)
    header.height_rule = WD_ROW_HEIGHT_RULE.AT_LEAST
    header.height = Cm(0.66)
    for idx, text in enumerate(headers):
        cell = header.cells[idx]
        cell.vertical_alignment = WD_CELL_VERTICAL_ALIGNMENT.CENTER
        set_cell_shading(cell, BLUE)
        set_cell_margins(cell)
        p = cell.paragraphs[0]
        p.alignment = WD_ALIGN_PARAGRAPH.CENTER
        p.paragraph_format.space_after = Pt(0)
        r = p.add_run(text)
        set_run_font(r, size=font_size, bold=True, color=RGBColor(255, 255, 255))

    for row_index, row_data in enumerate(rows):
        row = table.add_row()
        row.height_rule = WD_ROW_HEIGHT_RULE.AT_LEAST
        row.height = Cm(0.62)
        for idx, text in enumerate(row_data):
            cell = row.cells[idx]
            cell.vertical_alignment = WD_CELL_VERTICAL_ALIGNMENT.CENTER
            set_cell_margins(cell)
            if row_index % 2 == 1:
                set_cell_shading(cell, "F7F9FC")
            p = cell.paragraphs[0]
            p.paragraph_format.space_after = Pt(0)
            p.paragraph_format.line_spacing = 1.02
            if idx >= max(1, len(headers) - 2):
                p.alignment = WD_ALIGN_PARAGRAPH.CENTER
            r = p.add_run(str(text))
            set_run_font(r, size=font_size)
    return table


def add_caption(document, text):
    p = document.add_paragraph()
    p.alignment = WD_ALIGN_PARAGRAPH.CENTER
    p.paragraph_format.keep_with_next = True
    p.paragraph_format.space_before = Pt(3)
    p.paragraph_format.space_after = Pt(5)
    r = p.add_run(text)
    set_run_font(r, size=9, bold=True, color=TEXT_GRAY)
    return p


def add_picture(document, path, width_inches):
    p = document.add_paragraph()
    p.alignment = WD_ALIGN_PARAGRAPH.CENTER
    p.paragraph_format.keep_with_next = True
    p.paragraph_format.space_after = Pt(0)
    run = p.add_run()
    run.add_picture(str(path), width=Inches(width_inches))
    return p


def add_page_break(document):
    p = document.add_paragraph()
    p.add_run().add_break(WD_BREAK.PAGE)


def build_report():
    OUTPUT.parent.mkdir(parents=True, exist_ok=True)
    for required in (DASHBOARD_IMAGE, MAP_IMAGE, PARETO_IMAGE):
        if not required.exists():
            raise FileNotFoundError(required)

    doc = Document()
    configure_styles(doc)

    section = doc.sections[0]
    section.page_width = Inches(8.5)
    section.page_height = Inches(11.0)
    section.top_margin = Inches(0.72)
    section.bottom_margin = Inches(0.72)
    section.left_margin = Inches(0.78)
    section.right_margin = Inches(0.78)

    doc.core_properties.title = "NightWay 개발 진척 보고서"
    doc.core_properties.subject = "다중 교통수단 경로 의사결정 대시보드와 발표 시연"
    doc.core_properties.keywords = "NightWay, Pareto, ALT, OSRM, 경로 탐색, 대시보드"

    p = doc.add_paragraph(style="Title")
    p.paragraph_format.space_after = Pt(3)
    r = p.add_run("NightWay 개발 진척 보고서")
    set_run_font(r, size=27, bold=True)
    add_paragraph(doc, "다중 교통수단 경로 의사결정 대시보드와 발표 시연", bold=True, size=14, after=1)
    add_paragraph(doc, "대표 구간  건대입구역에서 일산동구청  |  2026. 11. 10.", color=TEXT_GRAY, size=9.5, after=7)

    add_heading(doc, "1 개발 진척 요약", level=1)
    add_paragraph(
        doc,
        "이번 단계에서는 기존 경로 탐색 엔진을 발표 가능한 의사결정 화면으로 확장했다. "
        "비용과 시간의 선택지, 교통수단별 시간 구성, 알고리즘 탐색량, 실제 도로 적용 범위를 한 화면에서 비교한다. "
        "실행 환경이 달라도 시연할 수 있도록 검증 저장 결과 3종을 즉시 불러오는 기능도 추가했다.",
        after=4,
    )

    add_heading(doc, "현재 확인 가능한 수치", level=2)
    add_table(
        doc,
        ["구분", "현재 결과", "발표에서 설명할 의미"],
        [
            ["그래프 규모", "노드 93개 · 엣지 2,777개", "버스·따릉이·도보·택시를 한 그래프에서 탐색"],
            ["비교 결과", "알고리즘 5개 · Pareto 후보 3개", "최저가와 최단시간 사이의 교환관계를 제시"],
            ["실제 도로", "캐시 6개 · 미검증 2,634개 제외", "대표 경로의 거리·시간·택시 요금과 지도선을 통일"],
            ["발표 안정성", "검증 저장 결과 3종", "실제 도로·대기시간·버스 요금 시연을 즉시 재현"],
        ],
        widths=[2.5, 4.1, 9.1],
        font_size=8.9,
    )

    add_heading(doc, "누적 구현 범위", level=2)
    add_table(
        doc,
        ["영역", "완료한 기능"],
        [
            ["탐색", "Dijkstra · A* · 시간 기준 ALT · 비용 시간 Pareto"],
            ["교통 규칙", "버스 1회 과금 · 따릉이 대여 이동 반납 · 예산 도보 제약"],
            ["시간 모델", "출발시각 · 가상 배차 · 대기 · 막차 · 자정 이후 도착"],
            ["데이터", "입력과 결과 검증 · 실제 도로 캐시 · 엄격 적용 모드"],
            ["사용성", "장소 자동완성 · 조건 변경 무효화 · 요청별 결과 보존"],
            ["발표", "의사결정 대시보드 · 발표 모드 · 시연 프리셋 · 직접 실행 링크"],
        ],
        widths=[3.0, 12.7],
        font_size=9.0,
    )

    add_page_break(doc)
    add_heading(doc, "2 새 의사결정 대시보드", level=1)
    add_paragraph(
        doc,
        "대표 조건을 불러오면 다음 화면이 한 번에 구성된다. 위쪽은 발표용 결론, 가운데는 후보와 알고리즘 비교, 아래쪽은 데이터 적용 범위와 상세 근거다.",
        after=4,
    )
    add_picture(doc, DASHBOARD_IMAGE, 5.65)
    add_caption(doc, "화면 1  발표 모드에서 실제 도로 검증 결과를 불러온 의사결정 대시보드")

    add_heading(doc, "화면에 추가한 시각화", level=2)
    add_table(
        doc,
        ["시각 요소", "설명"],
        [
            ["후보 카드", "비용 우선·균형·시간 우선 후보와 증감액을 바로 비교"],
            ["교통수단 타임라인", "도보·버스·따릉이·택시·대기시간 비중을 색으로 표시"],
            ["Pareto 산점도", "비용과 총 시간을 좌표로 놓아 세 후보의 교환관계를 표시"],
            ["탐색량 막대", "Dijkstra·A*·ALT가 확장한 상태 수와 실행시간을 함께 표시"],
            ["신뢰도 패널", "실제 도로 캐시·엄격 모드·제외 간선·자료 시각을 명시"],
        ],
        widths=[4.0, 11.7],
        font_size=8.8,
    )

    add_page_break(doc)
    add_heading(doc, "3 실제 도로 경로와 지도", level=1)
    add_paragraph(
        doc,
        "직선거리와 수동 입력값 중심이던 대표 이동 구간을 OSRM 도로 경로 캐시로 교체했다. 탐색 거리와 시간, 택시 요금, 지도 경로선이 같은 저장 데이터를 사용한다.",
        after=4,
    )
    add_picture(doc, MAP_IMAGE, 6.45)
    add_caption(doc, "화면 2  OpenStreetMap 배경 위 추천 후보 1  초록 도보  파랑 버스  주황 택시")
    add_table(
        doc,
        ["후보", "경로 구성", "비용", "시간"],
        [
            ["비용 우선", "도보 → 버스 → 택시", "25,647원", "85분"],
            ["균형 선택", "도보 → 따릉이 → 도보 → 버스 → 택시", "26,647원", "80분"],
            ["시간 우선", "택시 직행", "37,448원", "39분"],
        ],
        widths=[2.4, 8.3, 2.7, 2.3],
        font_size=8.8,
    )
    add_paragraph(
        doc,
        "현재 버스 구간은 실제 운행이 확인되지 않은 시연 연결이다. 실제 도로 캐시는 대표 도보 3개·자전거 1개·택시 2개 간선에 적용했고, 엄격 모드에서는 미검증 이동 간선 2,634개를 제외했다.",
        color=TEXT_GRAY,
        size=9.1,
        after=4,
    )

    add_page_break(doc)
    add_heading(doc, "4 비용 시간 선택지와 검증", level=1)
    add_picture(doc, PARETO_IMAGE, 4.45)
    add_caption(doc, "화면 3  실제 도로 경로를 반영한 비용 시간 Pareto 추천 결과")
    add_paragraph(
        doc,
        "후보 1은 가장 저렴하고, 후보 2는 1,000원을 더 내고 5분을 줄인다. 후보 3은 비용이 높지만 39분으로 가장 빠르다. 어느 한 후보도 비용과 시간을 동시에 모두 개선하지 못하므로 세 후보가 남는다.",
        size=9.5,
        after=4,
    )

    add_heading(doc, "검증 결과", level=2)
    add_table(
        doc,
        ["구분", "확인 결과"],
        [
            ["새 웹 기능", "UI 렌더 39개 · 웹 API 22개 확인 전체 통과"],
            ["전체 회귀", "C++ 전체 통과 · Python 127개 · JavaScript 110개 통과"],
            ["오프라인 시연", "저장 결과 복제 후 개략 지도와 Pareto 이미지 재생성 확인"],
            ["현재 한계", "대표 6개 도로 간선 · 시연 버스 · 실시간 교통과 공식 운행표 미반영"],
        ],
        widths=[3.5, 12.2],
        font_size=8.8,
    )

    add_heading(doc, "발표 시연 순서", level=2)
    add_numbered(doc, 1, "실제 도로 프리셋을 눌러 후보 3개와 신뢰도 패널을 설명한다.")
    add_numbered(doc, 2, "대기시간 프리셋에서 23시 50분 출발의 버스 대기 차이를 비교한다.")
    add_numbered(doc, 3, "버스 요금 프리셋에서 같은 노선 연속 탑승이 한 번만 과금되는지 확인한다.")

    add_heading(doc, "다음 개발 우선순위", level=2)
    add_paragraph(
        doc,
        "공식 버스 노선 형상과 운행 자료 연결을 먼저 진행하고, 도로 경로 캐시를 전체 도보·따릉이·택시 연결로 확대한다. 이후 출발시각별 반복 실험과 웹 전체 응답시간 측정을 자동화한다.",
        size=9.8,
        after=0,
    )

    doc.save(str(OUTPUT))
    print(OUTPUT)


if __name__ == "__main__":
    build_report()
