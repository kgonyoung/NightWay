from __future__ import annotations

import json
from pathlib import Path

from docx import Document
from docx.enum.table import WD_CELL_VERTICAL_ALIGNMENT, WD_TABLE_ALIGNMENT
from docx.enum.text import WD_ALIGN_PARAGRAPH, WD_BREAK
from docx.oxml import OxmlElement
from docx.oxml.ns import qn
from docx.shared import Cm, Inches, Pt, RGBColor
from PIL import Image


ROOT = Path(__file__).resolve().parents[1]
REFERENCE = ROOT.parent / "NightWay_최종개발보고서_20261126.docx"
OUTPUT = ROOT.parent / "NightWay_Report_20261126_Implementation_Plan.docx"
WORK = ROOT / ".doc_work" / "readable_report_20261126"
ASSETS = ROOT / "output" / "report_assets_20261126"
VALIDATION = ROOT / "output" / "official_route_validation_20261126.json"

STATUS_IMAGE = WORK / "official_status.png"
SEARCH_IMAGE = WORK / "hongdae_search.png"
RESULT_IMAGE = WORK / "hongdae_result.png"
DETAIL_IMAGE = WORK / "hongdae_stop_change.png"

NAVY = "1F4E79"
PALE_BLUE = "EAF2F8"
LIGHT_GRAY = "D9D9D9"
BLACK = RGBColor(0, 0, 0)
GRAY = RGBColor(89, 89, 89)
BLUE = RGBColor(31, 78, 121)


def set_run_font(run, size=None, bold=None, color=BLACK):
    run.font.name = "Malgun Gothic"
    fonts = run._element.get_or_add_rPr().get_or_add_rFonts()
    for name in ("ascii", "hAnsi", "eastAsia"):
        fonts.set(qn(f"w:{name}"), "Malgun Gothic")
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


def configure_styles(document):
    for style_name, size, bold in (
        ("Normal", 11, False),
        ("Title", 26, True),
        ("Heading 1", 19, True),
        ("Heading 2", 14, True),
    ):
        style = document.styles[style_name]
        style.font.name = "Malgun Gothic"
        style.font.size = Pt(size)
        style.font.bold = bold
        style.font.color.rgb = BLACK
        fonts = style._element.get_or_add_rPr().get_or_add_rFonts()
        for name in ("ascii", "hAnsi", "eastAsia"):
            fonts.set(qn(f"w:{name}"), "Malgun Gothic")
    normal = document.styles["Normal"]
    normal.paragraph_format.space_after = Pt(6)
    normal.paragraph_format.line_spacing = 1.2

    for style_name in ("Title", "Heading 1", "Heading 2"):
        ppr = document.styles[style_name]._element.get_or_add_pPr()
        border = ppr.find(qn("w:pBdr"))
        if border is not None:
            ppr.remove(border)


def set_cell_shading(cell, fill):
    tc_pr = cell._tc.get_or_add_tcPr()
    shading = tc_pr.find(qn("w:shd"))
    if shading is None:
        shading = OxmlElement("w:shd")
        tc_pr.append(shading)
    shading.set(qn("w:fill"), fill)


def set_cell_margins(cell, top=150, start=150, bottom=150, end=150):
    tc_pr = cell._tc.get_or_add_tcPr()
    margins = tc_pr.first_child_found_in("w:tcMar")
    if margins is None:
        margins = OxmlElement("w:tcMar")
        tc_pr.append(margins)
    for name, value in (("top", top), ("start", start), ("bottom", bottom), ("end", end)):
        node = margins.find(qn(f"w:{name}"))
        if node is None:
            node = OxmlElement(f"w:{name}")
            margins.append(node)
        node.set(qn("w:w"), str(value))
        node.set(qn("w:type"), "dxa")


def set_table_borders(table):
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
        element.set(qn("w:sz"), "6")
        element.set(qn("w:color"), LIGHT_GRAY)


def set_cell_width(cell, width_cm):
    cell.width = Cm(width_cm)
    tc_pr = cell._tc.get_or_add_tcPr()
    width = tc_pr.find(qn("w:tcW"))
    if width is None:
        width = OxmlElement("w:tcW")
        tc_pr.append(width)
    width.set(qn("w:w"), str(int(Cm(width_cm).twips)))
    width.set(qn("w:type"), "dxa")


def add_title(document):
    paragraph = document.add_paragraph(style="Title")
    paragraph.paragraph_format.space_after = Pt(5)
    run = paragraph.add_run("NightWay 개발 결과 보고서")
    set_run_font(run, 26, True, BLACK)

    paragraph = document.add_paragraph()
    paragraph.paragraph_format.space_after = Pt(2)
    run = paragraph.add_run("서울 심야버스 경로 안내 기능 개선")
    set_run_font(run, 14, True, BLUE)

    paragraph = document.add_paragraph()
    paragraph.paragraph_format.space_after = Pt(16)
    run = paragraph.add_run("2026년 11월 26일")
    set_run_font(run, 10, False, GRAY)


def add_heading(document, text, level=1):
    paragraph = document.add_paragraph(style="Heading 1" if level == 1 else "Heading 2")
    paragraph.paragraph_format.keep_with_next = True
    paragraph.paragraph_format.space_before = Pt(10 if level == 1 else 8)
    paragraph.paragraph_format.space_after = Pt(7 if level == 1 else 5)
    run = paragraph.add_run(text)
    set_run_font(run, 19 if level == 1 else 14, True, BLACK)
    return paragraph


def add_body(document, text, bold=False, color=BLACK, after=7):
    paragraph = document.add_paragraph()
    paragraph.paragraph_format.space_after = Pt(after)
    paragraph.paragraph_format.line_spacing = 1.22
    run = paragraph.add_run(text)
    set_run_font(run, 11, bold, color)
    return paragraph


def add_lead_body(document, lead, text):
    paragraph = document.add_paragraph()
    paragraph.paragraph_format.space_after = Pt(7)
    paragraph.paragraph_format.line_spacing = 1.22
    run = paragraph.add_run(f"{lead}  ")
    set_run_font(run, 11, True, BLUE)
    run = paragraph.add_run(text)
    set_run_font(run, 11, False, BLACK)
    return paragraph


def add_bullet(document, text):
    paragraph = document.add_paragraph()
    paragraph.paragraph_format.left_indent = Cm(0.55)
    paragraph.paragraph_format.first_line_indent = Cm(-0.35)
    paragraph.paragraph_format.space_after = Pt(5)
    paragraph.paragraph_format.line_spacing = 1.18
    run = paragraph.add_run(f"•  {text}")
    set_run_font(run, 11, False, BLACK)
    return paragraph


def add_numbered(document, number, text):
    paragraph = document.add_paragraph()
    paragraph.paragraph_format.left_indent = Cm(0.6)
    paragraph.paragraph_format.first_line_indent = Cm(-0.45)
    paragraph.paragraph_format.space_after = Pt(6)
    paragraph.paragraph_format.line_spacing = 1.18
    run = paragraph.add_run(f"{number}.  ")
    set_run_font(run, 11, True, BLUE)
    run = paragraph.add_run(text)
    set_run_font(run, 11, False, BLACK)
    return paragraph


def add_table(document, headers, rows, widths_cm, center_columns=None, font_size=9.6):
    center_columns = set(center_columns or [])
    table = document.add_table(rows=1, cols=len(headers))
    table.alignment = WD_TABLE_ALIGNMENT.CENTER
    table.autofit = False
    set_table_borders(table)

    for index, text in enumerate(headers):
        cell = table.rows[0].cells[index]
        set_cell_width(cell, widths_cm[index])
        set_cell_shading(cell, NAVY)
        set_cell_margins(cell)
        cell.vertical_alignment = WD_CELL_VERTICAL_ALIGNMENT.CENTER
        paragraph = cell.paragraphs[0]
        paragraph.alignment = WD_ALIGN_PARAGRAPH.CENTER
        paragraph.paragraph_format.space_after = Pt(0)
        run = paragraph.add_run(text)
        set_run_font(run, font_size, True, RGBColor(255, 255, 255))

    for row_index, values in enumerate(rows):
        row = table.add_row()
        for index, value in enumerate(values):
            cell = row.cells[index]
            set_cell_width(cell, widths_cm[index])
            set_cell_margins(cell)
            cell.vertical_alignment = WD_CELL_VERTICAL_ALIGNMENT.CENTER
            if row_index % 2 == 1:
                set_cell_shading(cell, PALE_BLUE)
            paragraph = cell.paragraphs[0]
            paragraph.alignment = WD_ALIGN_PARAGRAPH.CENTER if index in center_columns else WD_ALIGN_PARAGRAPH.LEFT
            paragraph.paragraph_format.space_after = Pt(0)
            paragraph.paragraph_format.line_spacing = 1.12
            run = paragraph.add_run(str(value))
            set_run_font(run, font_size, False, BLACK)
    spacer = document.add_paragraph()
    spacer.paragraph_format.space_after = Pt(1)
    return table


def add_picture(document, path, width_inches):
    paragraph = document.add_paragraph()
    paragraph.alignment = WD_ALIGN_PARAGRAPH.CENTER
    paragraph.paragraph_format.keep_with_next = True
    paragraph.paragraph_format.space_after = Pt(0)
    paragraph.add_run().add_picture(str(path), width=Inches(width_inches))


def add_caption(document, text):
    paragraph = document.add_paragraph()
    paragraph.alignment = WD_ALIGN_PARAGRAPH.CENTER
    paragraph.paragraph_format.space_before = Pt(4)
    paragraph.paragraph_format.space_after = Pt(9)
    run = paragraph.add_run(text)
    set_run_font(run, 9.2, False, GRAY)


def add_source(document, text):
    paragraph = document.add_paragraph()
    paragraph.alignment = WD_ALIGN_PARAGRAPH.RIGHT
    paragraph.paragraph_format.space_after = Pt(2)
    run = paragraph.add_run(text)
    set_run_font(run, 8.5, False, GRAY)


def page_break(document):
    document.add_paragraph().add_run().add_break(WD_BREAK.PAGE)


def crop(source, target, box):
    with Image.open(source) as image:
        image.crop(box).save(target, optimize=True)


def prepare_images():
    WORK.mkdir(parents=True, exist_ok=True)
    crop(ASSETS / "01_home_official_status.png", STATUS_IMAGE, (10, 70, 370, 355))
    crop(ASSETS / "02_hongdae_stop_search.png", SEARCH_IMAGE, (10, 360, 370, 745))
    crop(ASSETS / "03_hongdae_to_seoul_result.png", RESULT_IMAGE, (380, 420, 1580, 790))
    crop(ASSETS / "04_hongdae_to_seoul_full.png", DETAIL_IMAGE, (380, 2150, 1580, 2605))


def build():
    for path in (REFERENCE, VALIDATION, ASSETS / "01_home_official_status.png"):
        if not path.exists():
            raise FileNotFoundError(path)
    prepare_images()
    evidence = json.loads(VALIDATION.read_text(encoding="utf-8"))

    document = Document(REFERENCE)
    clear_body(document)
    configure_styles(document)
    document.core_properties.title = "NightWay 개발 결과 보고서"
    document.core_properties.subject = "서울 심야버스 경로 안내 기능 개선"
    document.core_properties.comments = "쉬운 설명과 다음 개발 계획을 반영한 수정본"

    add_title(document)
    add_body(
        document,
        "이번 개발에서는 기존에 임의로 넣었던 이동 연결을 실제 실행에서 제외했다. 현재 앱은 서울시가 공개한 심야버스 정류소와 노선 순서를 이용해 경로를 찾는다.",
    )
    add_body(
        document,
        "정류소 검색, 경로 비교, 결과 저장과 다시 열기는 사용할 수 있다. 다만 버스 도착 예정시간과 도로 정체 정보는 아직 받아오지 않기 때문에 화면의 이동시간은 예상값이다.",
        bold=True,
        color=BLUE,
        after=10,
    )
    add_body(
        document,
        "마지막 쪽의 공식 자료 자동 갱신과 도로 모양 경로선은 다음 개발에서 구현하고 확인할 기능이다. 실제 구현과 화면 확인이 끝난 뒤 완료 결과로 바꿔 기록한다.",
        color=GRAY,
        after=10,
    )

    add_heading(document, "현재 상태")
    add_table(
        document,
        ["심야버스 노선", "노선별 정류소 기록", "선택 가능한 정류소", "확인한 이동 구간"],
        [["14개", "2,100개", "1,483개", "5개 모두 성공"]],
        [3.8, 3.8, 4.4, 4.4],
        center_columns={0, 1, 2, 3},
        font_size=10.2,
    )

    add_heading(document, "1 이번 개발에서 바뀐 점")
    add_bullet(document, "기존에 임의로 만들었던 버스, 택시, 따릉이 연결을 현재 실행 경로에서 제거했다.")
    add_bullet(document, "서울시가 공개한 심야버스 정류소와 노선 순서만 사용하도록 하나로 정리했다.")
    add_bullet(document, "이름이 같은 정류소는 정류소 번호와 다음 정류소를 함께 보여 주도록 바꿨다.")
    add_bullet(document, "찾은 경로를 저장하고 다시 열거나 단계별 안내를 복사할 수 있게 했다.")

    page_break(document)
    add_heading(document, "2 어떤 데이터를 사용하고 있는가")
    add_body(
        document,
        "앱에는 2026년 11월 2일에 저장한 서울시 심야버스 자료가 들어 있다. 이 자료에는 14개 노선과 각 노선이 지나가는 정류소 순서가 포함되어 있다.",
    )
    add_picture(document, STATUS_IMAGE, 3.35)
    add_caption(document, "앱 화면에서 확인할 수 있는 자료 기준일과 노선 수")

    add_lead_body(
        document,
        "자료를 받는 방식",
        "앱을 열 때마다 서울시 사이트에서 새 자료를 받는 방식은 아니다. 미리 저장해 둔 공식 자료를 사용하므로 인터넷이 불안정해도 경로 계산은 가능하지만, 서울시 자료가 바뀌면 별도로 갱신해야 한다.",
    )
    add_lead_body(
        document,
        "운행시간 정보",
        "노선 전체의 첫차, 막차, 배차 간격은 참고용으로 보여 준다. 특정 정류소에 버스가 몇 분 뒤 도착하는지는 아직 알 수 없다.",
    )
    add_lead_body(
        document,
        "서울시 원본의 가상 표기",
        "서울시 공개 파일에는 이름에 가상이라고 적힌 정류소가 7개 있다. 앱이 임의로 만든 정류소가 아니다. 실제 승차 장소로 오해하지 않도록 검색 목록에서는 숨기고 노선 순서를 잇는 계산에만 사용한다.",
    )
    add_source(document, "자료 출처  서울 열린데이터광장 심야버스 노선별 정류소 정보")

    page_break(document)
    add_heading(document, "3 정류소를 찾고 경로를 확인하는 방법")
    add_body(
        document,
        "출발지와 도착지에 정류소 이름을 입력하면 검색 결과가 나온다. 같은 이름이 여러 개일 때는 서울시 정류소 번호와 다음 정류소를 보고 실제 승차 위치를 구분할 수 있다.",
    )
    add_picture(document, SEARCH_IMAGE, 3.45)
    add_caption(document, "홍대입구역 검색 결과에서 정류소 번호와 다음 정류소를 확인하는 모습")
    add_numbered(document, 1, "정류소 이름을 입력한다.")
    add_numbered(document, 2, "정류소 번호와 다음 정류소를 확인한다.")
    add_numbered(document, 3, "출발지와 도착지를 선택한 뒤 경로 찾기를 누른다.")

    page_break(document)
    add_heading(document, "이름이 같은 정류소 사이의 이동")
    add_body(
        document,
        "도로 반대편처럼 이름은 같지만 위치가 다른 정류소로 걸어가야 할 때는 두 정류소 번호를 함께 표시한다. 따라서 홍대입구역에서 홍대입구역으로 이동한다고만 보이던 문제를 줄였다.",
    )
    add_picture(document, DETAIL_IMAGE, 6.3)
    add_caption(document, "정류소 113000414에서 113000422로 걸어가는 단계")

    page_break(document)
    add_heading(document, "4 다섯 구간을 직접 확인한 결과")
    add_body(
        document,
        "웹 화면에서 실제 경로 계산 프로그램을 실행해 서울의 다섯 구간을 확인했다. 아래 시간은 현재 계산 방식으로 나온 예상시간이며 실제 버스 대기시간은 포함하지 않는다.",
    )
    rows = []
    for item in evidence["cases"]:
        cheap = item["cheapest"]
        fast = item["fastest"]
        rows.append(
            [
                item["case"],
                f"{cheap['costWon']:,}원\n{cheap['estimatedMinutes']}분\n{' → '.join(cheap['busRoutes'])}",
                f"{fast['estimatedMinutes']}분\n{fast['costWon']:,}원\n{' → '.join(fast['busRoutes'])}",
            ]
        )
    add_table(
        document,
        ["이동 구간", "가장 저렴한 경로", "가장 빠른 경로"],
        rows,
        [5.4, 5.5, 5.5],
        center_columns={1, 2},
        font_size=9.5,
    )
    add_lead_body(
        document,
        "강남역에서 동대문역",
        "N13을 한 번 타면 2,500원에 약 47분이 걸린다. N37에서 N15로 갈아타면 5,000원이지만 약 40분으로 7분 빠르다.",
    )
    add_lead_body(
        document,
        "구파발역에서 건대입구역",
        "N37에서 N62로 갈아타는 경로가 나왔다. 한 노선만 이용하는 경로뿐 아니라 버스를 갈아타는 경로도 계산할 수 있음을 확인했다.",
    )
    add_source(document, "확인 조건  예산 50,000원  최대 도보 60분")

    page_break(document)
    add_heading(document, "5 홍대입구역에서 서울역까지의 실행 화면")
    add_body(
        document,
        "홍대입구역에서 숭례문 서울역4번출구까지 N51을 이용하는 경로다. 현재 계산에서는 요금 2,500원, 예상시간 29분, 도보 2분으로 나온다.",
    )
    add_picture(document, RESULT_IMAGE, 6.35)
    add_caption(document, "홍대입구역에서 서울역까지 저장한 경로를 다시 연 화면")

    add_heading(document, "화면에서 확인할 수 있는 내용")
    add_bullet(document, "이용할 심야버스 노선과 정류소별 이동 순서")
    add_bullet(document, "계산한 요금과 예상 이동시간, 도보시간")
    add_bullet(document, "저렴한 경로와 빠른 경로가 다를 때 두 경로의 차이")
    add_bullet(document, "사용한 자료의 기준일과 실시간 정보가 아니라는 안내")
    page_break(document)
    add_heading(document, "6 다음 개발에서 추가할 기능")
    add_body(
        document,
        "아래 두 기능은 아직 구현과 확인이 끝나지 않았다. 기능을 만든 뒤 실제 실행 화면과 검사 결과를 이 보고서에 추가한다.",
        bold=True,
        color=BLUE,
    )
    add_table(
        document,
        ["추가할 기능", "현재 상태", "구현 후 달라지는 점"],
        [
            ["공식 자료 자동 갱신", "저장해 둔 2026년 11월 2일 자료 사용", "서울시 사이트의 새 파일을 확인하고 검사한 뒤 안전하게 교체"],
            ["도로 모양 경로선", "정류소 위치와 이동 구간을 단순한 선으로 표시", "공식 정류소 순서를 따라 실제 도로 모양에 가까운 참고선 표시"],
        ],
        [4.2, 5.8, 6.4],
        center_columns={0},
        font_size=9.2,
    )

    add_heading(document, "구현하고 확인하는 순서")
    add_numbered(document, 1, "서울시 사이트에서 가장 최근 파일의 날짜를 확인한다.")
    add_numbered(document, 2, "새 파일을 내려받아 노선 수, 정류소 수와 좌표 오류를 검사한다.")
    add_numbered(document, 3, "검사를 통과한 자료만 기존 파일과 바꾸고 화면에 갱신일을 표시한다.")
    add_numbered(document, 4, "공식 정류소 순서를 따라 도로 모양 경로선을 만들고 지도에서 확인한다.")

    add_heading(document, "그다음 작업")
    add_bullet(document, "정류소별 버스 도착 예정시간을 받아와 화면에 표시한다.")
    add_bullet(document, "버스를 기다리는 시간을 포함해 전체 이동시간을 다시 계산한다.")

    add_heading(document, "자료 출처")
    add_source(document, "심야버스 노선과 정류소  https://data.seoul.go.kr/dataList/OA-1095/L/1/datasetView.do")
    add_source(document, "서울시 심야버스 안내  https://news.seoul.go.kr/traffic/archives/27974")
    add_source(document, "실시간 버스 도착정보  https://data.seoul.go.kr/dataList/OA-1091/L/1/datasetView.do")

    OUTPUT.parent.mkdir(parents=True, exist_ok=True)
    document.save(OUTPUT)
    print(OUTPUT)


if __name__ == "__main__":
    build()
