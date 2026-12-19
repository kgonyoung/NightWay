from __future__ import annotations

import json
from pathlib import Path

from docx import Document
from docx.enum.text import WD_ALIGN_PARAGRAPH, WD_BREAK
from docx.shared import Pt, RGBColor
from PIL import Image

import build_final_submission_20261112 as legacy


ROOT = Path(__file__).resolve().parents[1]
REFERENCE = ROOT.parent / "NightWay_최종개발보고서_20261112.docx"
OUTPUT = ROOT.parent / "NightWay_최종개발보고서_20261126.docx"
WORK = ROOT / ".doc_work" / "final_submission_20261126"
ASSETS = ROOT / "output" / "report_assets_20261126"
VALIDATION = ROOT / "output" / "official_route_validation_20261126.json"

STATUS_CROP = WORK / "official_status_crop.png"
SEARCH_CROP = WORK / "hongdae_search_crop.png"
RESULT_CROP = WORK / "route_result_crop.png"
DETAIL_CROP = WORK / "same_name_detail_crop.png"

BLUE = RGBColor(47, 85, 151)
LIGHT_BLUE = RGBColor(68, 114, 196)
TEXT_GRAY = RGBColor(89, 89, 89)


def crop(source: Path, destination: Path, box: tuple[int, int, int, int]) -> None:
    with Image.open(source) as image:
        image.crop(box).save(destination, optimize=True)


def prepare_images() -> None:
    WORK.mkdir(parents=True, exist_ok=True)
    crop(ASSETS / "01_home_official_status.png", STATUS_CROP, (10, 70, 370, 355))
    crop(ASSETS / "02_hongdae_stop_search.png", SEARCH_CROP, (10, 360, 370, 745))
    crop(ASSETS / "03_hongdae_to_seoul_result.png", RESULT_CROP, (380, 60, 1580, 1170))
    crop(ASSETS / "04_hongdae_to_seoul_full.png", DETAIL_CROP, (380, 2150, 1580, 2605))


def title(document: Document) -> None:
    paragraph = document.add_paragraph(style="Title")
    paragraph.paragraph_format.space_after = Pt(4)
    run = paragraph.add_run("NightWay 최종 개발 보고서")
    legacy.set_run_font(run, size=27, bold=True, color=RGBColor(0, 0, 0))

    paragraph = document.add_paragraph()
    paragraph.paragraph_format.space_after = Pt(1)
    run = paragraph.add_run("공식 데이터 단일화와 실사용형 경로 탐색")
    legacy.set_run_font(run, size=14, bold=True, color=LIGHT_BLUE)

    paragraph = document.add_paragraph()
    paragraph.paragraph_format.space_after = Pt(7)
    run = paragraph.add_run("서울 심야버스 14개 노선  |  2026년 11월 26일")
    legacy.set_run_font(run, size=9.5, color=TEXT_GRAY)


def page_break(document: Document) -> None:
    document.add_paragraph().add_run().add_break(WD_BREAK.PAGE)


def build() -> None:
    for required in (
        REFERENCE,
        VALIDATION,
        ASSETS / "01_home_official_status.png",
        ASSETS / "02_hongdae_stop_search.png",
        ASSETS / "03_hongdae_to_seoul_result.png",
        ASSETS / "04_hongdae_to_seoul_full.png",
    ):
        if not required.exists():
            raise FileNotFoundError(required)

    prepare_images()
    evidence = json.loads(VALIDATION.read_text(encoding="utf-8"))
    dataset = evidence["dataset"]

    document = Document(REFERENCE)
    legacy.clear_body(document)
    legacy.configure_styles(document)
    document.core_properties.title = "NightWay 최종 개발 보고서"
    document.core_properties.subject = "공식 데이터 단일화와 실사용형 경로 탐색"
    document.core_properties.comments = "2026년 11월 12일 보고서 이후 갱신본"

    title(document)
    legacy.add_heading(document, "1 이번 갱신의 결론")
    legacy.add_body(
        document,
        "이번 개발에서는 발표용 더미 연결을 늘리는 대신 실제 사용 흐름을 정리했다. 실행 모드는 서울시 공식 심야버스 정적 자료 하나로 통합했고, 정류소 검색부터 경로 저장·재열기·단계별 안내까지 한 화면에서 이어지도록 했다.",
    )
    legacy.add_table(
        document,
        ["구분", "2026년 11월 12일", "2026년 11월 26일"],
        [
            ["데이터 모드", "시연 데이터와 실제 도로 시연 중심", "공식 정적 심야버스 데이터 단일 모드"],
            ["교통수단", "버스·택시·따릉이·도보 혼합 시연", "공식 심야버스와 인접 정류소 도보 환승"],
            ["시간 처리", "가상 운행표와 대기시간", "정류소 간 추정시간, 대기·실시간 미반영"],
            ["사용 흐름", "발표 프리셋과 후보 비교", "공식 정류소 검색·경로 탐색·저장·복사·인쇄"],
            ["검증", "대표 시연 구간 중심", "서울 내 대표 구간 5개 실제 실행 PASS"],
        ],
        [3.0, 6.5, 6.9],
        font_size=8.8,
        center_columns={0},
    )
    legacy.add_heading(document, "핵심 수치", level=2)
    legacy.add_table(
        document,
        ["공식 노선", "정류소 순서", "그래프 노드", "전체 간선", "선택 가능 정류소"],
        [["14개", "2,100개", "1,490개", "6,768개", "1,483개"]],
        [3.0, 3.2, 3.2, 3.2, 3.8],
        font_size=9.0,
        center_columns={0, 1, 2, 3, 4},
    )
    legacy.add_body(
        document,
        "자동 검증은 C++ 전체, Python 141개, JavaScript 화면 17개·지도 전환 8개·검색 비동기 17개가 모두 통과했다.",
        size=9.8,
        bold=True,
        color=BLUE,
        after=0,
    )

    page_break(document)
    legacy.add_heading(document, "2 공식 데이터 단일화")
    legacy.add_body(
        document,
        f"현재 앱은 {dataset['source']} 스냅샷만 읽는다. 자료 기준일은 {dataset['sourceDate']}이며 N13부터 N75까지 14개 심야버스 노선과 2,100개 정류소 순서를 포함한다. demo·official 프로필 구분과 발표용 수동 연결은 실행 경로에서 제거했다.",
    )
    legacy.add_picture(document, STATUS_CROP, 3.15)
    legacy.add_caption(document, "화면 1  실제 웹 화면의 공식 데이터 상태")
    legacy.add_table(
        document,
        ["자료", "현재 사용 방식", "해석"],
        [
            ["노선·정류소 순서", "경로 그래프에 직접 사용", "서울시 공식 정적 스냅샷"],
            ["심야버스 운행시간", "결과 화면의 참고표", "노선 전체 범위이며 정류소별 시각 아님"],
            ["버스 요금", "새 노선 탑승 시 2,500원", "환승 할인은 아직 미반영"],
            ["실시간 도착·교통", "사용하지 않음", "API 키·호출·검증 연결 전"],
        ],
        [4.0, 5.7, 6.7],
        font_size=8.8,
        center_columns={0},
    )
    legacy.add_heading(document, "공식 원본의 ‘가상’ 표기 처리", level=2)
    legacy.add_body(
        document,
        "서울시 원본에는 이름 자체가 ‘(가상)’으로 기록된 정류소 순서용 레코드가 22회, 고유 ID 기준 7개 있다. 이 레코드는 노선 순서 연결을 유지하기 위해 내부 그래프에는 남기되, 사용자가 실제 승차 지점으로 오해하지 않도록 검색 선택 목록에서는 제외했다.",
        size=9.7,
    )
    legacy.add_source(document, "출처  서울 열린데이터광장 OA-1095  |  서울시 심야버스 안내 갱신 2026-03-20")

    page_break(document)
    legacy.add_heading(document, "3 동일 이름 정류소 사용성 개선")
    legacy.add_body(
        document,
        "홍대입구역처럼 도로 방향에 따라 이름이 같은 정류소가 둘 이상 존재한다. 기존에는 이름만 보여 어느 승강장인지 알기 어려웠다. 현재 검색 결과는 서울시 정류소 ID, 노선, 노선 내 순번, 다음 물리 정류소를 함께 표시한다.",
    )
    legacy.add_picture(document, SEARCH_CROP, 3.25)
    legacy.add_caption(document, "화면 2  홍대입구역 검색 결과의 ID·노선·순번·다음 정류소 표시")
    legacy.add_heading(document, "경로 단계에서도 구분", level=2)
    legacy.add_body(
        document,
        "이름이 같은 두 정류소 사이를 도보로 이동해야 할 때 ‘홍대입구역 → 홍대입구역’이라고만 쓰지 않는다. ‘같은 이름의 다른 정류소로 도보 이동’과 두 정류소 ID를 함께 표시한다.",
        size=9.7,
    )
    legacy.add_picture(document, DETAIL_CROP, 6.25)
    legacy.add_caption(document, "화면 3  정류소 113000414에서 113000422로 이동하는 단계 표시")

    page_break(document)
    legacy.add_heading(document, "4 대표 경로 5개 실제 실행 검증")
    legacy.add_body(
        document,
        "웹 API가 실제 C++ 탐색 프로그램을 실행하도록 한 뒤 예산 50,000원·최대 도보 60분 조건으로 다섯 구간을 검증했다. PASS는 공식 정적 데이터 모델 확인, 비어 있지 않은 경로 반환, 저장 결과 생성까지 성공했다는 뜻이다.",
    )
    rows = []
    for case in evidence["cases"]:
        cheapest = case["cheapest"]
        fastest = case["fastest"]
        rows.append(
            [
                case["case"],
                "PASS",
                f"{cheapest['costWon']:,}원 · {cheapest['estimatedMinutes']}분\n{' → '.join(cheapest['busRoutes'])}",
                f"{fastest['estimatedMinutes']}분 · {fastest['costWon']:,}원\n{' → '.join(fastest['busRoutes'])}",
            ]
        )
    legacy.add_table(
        document,
        ["검증 구간", "결과", "최저비용", "최단시간"],
        rows,
        [5.0, 2.0, 4.7, 4.7],
        font_size=8.5,
        center_columns={1},
    )
    legacy.add_heading(document, "발표에 적합한 비교 사례", level=2)
    legacy.add_body(
        document,
        "강남역에서 동대문역은 N13 직행이 2,500원·47분으로 저렴하고, N37에서 N15로 갈아타는 경로가 5,000원·40분으로 7분 빠르다. 하나의 정답을 강요하지 않고 비용과 시간의 교환관계를 보여 주는 사례다.",
        size=9.8,
        bold=True,
        color=BLUE,
    )
    legacy.add_body(
        document,
        "구파발역에서 건대입구역은 N37에서 N62로 환승하는 장거리 경로가 반환됐다. 따라서 단일 노선뿐 아니라 노선 간 연결도 실제 그래프에서 동작함을 확인했다.",
        size=9.7,
    )
    legacy.add_source(document, "검증 증거  output/official_route_validation_20261126.json")

    page_break(document)
    legacy.add_heading(document, "5 실제 웹 결과 화면")
    legacy.add_body(
        document,
        "홍대입구역에서 숭례문·서울역4번출구까지 N51을 이용하는 결과다. 비용 2,500원, 추정 29분, 도보 2분으로 계산됐으며 공식 정적 데이터와 추정 이동 모델임을 화면에서 함께 알린다.",
    )
    legacy.add_picture(document, RESULT_CROP, 6.35)
    legacy.add_caption(document, "화면 4  홍대입구역에서 서울역까지 실제 저장 결과를 다시 연 화면")
    legacy.add_heading(document, "사용자가 할 수 있는 것", level=2)
    legacy.add_bullet(document, "서울시 공식 심야버스 정류소 이름으로 출발지와 도착지를 검색하고 선택한다.")
    legacy.add_bullet(document, "예산과 최대 도보 시간을 적용해 최저비용·최단시간·Pareto 후보를 비교한다.")
    legacy.add_bullet(document, "결과 링크 저장, 단계별 안내 복사, 인쇄, 공식 운행시간 참고표 확인이 가능하다.")

    page_break(document)
    legacy.add_heading(document, "6 현재 가능한 범위와 한계")
    legacy.add_table(
        document,
        ["항목", "현재 가능한 범위", "남은 한계"],
        [
            ["경로", "공식 노선 순서와 인접 정류소 도보 환승", "실시간 운행 여부와 차량 위치 미확인"],
            ["시간", "정류소 간 추정 이동시간 비교", "대기·정체·방향별 출발시각 미반영"],
            ["요금", "새 노선 탑승마다 2,500원 계산", "교통카드 환승 할인 미반영"],
            ["지도", "정류소 좌표와 탐색 구간 시각화", "버스 실제 주행 형상·보행 도로 형상 미완성"],
            ["데이터", "공식 스냅샷과 공식 노선 범위", "자동 갱신·장애 복구·실시간 API 미연결"],
        ],
        [3.1, 6.4, 6.9],
        font_size=8.6,
        center_columns={0},
    )
    legacy.add_heading(document, "다음 개발 우선순위", level=2)
    legacy.add_table(
        document,
        ["순위", "개선 항목", "완료 기준"],
        [
            ["1", "실시간 버스 도착 API 연결", "정류소별 도착예정시간과 갱신시각 표시"],
            ["2", "대기시간 포함 경로 재계산", "출발시각에 따라 가능한 경로와 총시간 변경"],
            ["3", "공식 데이터 자동 갱신", "원본 변경 감지·검증·롤백 가능한 배치"],
            ["4", "실제 도로·노선 형상 확대", "보행·버스 구간이 실제 도로선을 따라 표시"],
            ["5", "모바일 현장 검증", "홍대·강남·건대에서 승강장 선택과 안내 확인"],
        ],
        [2.0, 6.4, 8.0],
        font_size=8.6,
        center_columns={0},
    )
    legacy.add_heading(document, "발표용 요약", level=2)
    legacy.add_body(
        document,
        "“이전에는 알고리즘과 시연 기능을 보여 주는 데 집중했다면, 이번에는 발표용 더미 연결을 실행 경로에서 제거하고 서울시 공식 심야버스 데이터 하나로 통합했습니다. 홍대처럼 같은 이름의 정류소도 ID와 다음 정류소로 구분할 수 있고, 서울 주요 구간 5개를 실제 프로그램으로 검증했습니다. 다만 현재 시간은 추정값이며 실시간 도착·대기·교통 상황은 아직 연결하지 않았습니다. 다음 단계는 실시간 도착 API와 출발시각 기반 재계산입니다.”",
        size=10.0,
        after=5,
    )
    legacy.add_source(document, "공식 노선·정류소  https://data.seoul.go.kr/dataList/OA-1095/L/1/datasetView.do")
    legacy.add_source(document, "공식 심야버스 안내  https://news.seoul.go.kr/traffic/archives/27974")
    legacy.add_source(document, "실시간 버스 도착정보 후보  https://data.seoul.go.kr/dataList/OA-1091/L/1/datasetView.do")

    OUTPUT.parent.mkdir(parents=True, exist_ok=True)
    document.save(OUTPUT)
    print(OUTPUT)


if __name__ == "__main__":
    build()
