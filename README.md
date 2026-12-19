# NightWay

**건국대학교 컴퓨터공학부 졸업프로젝트 결과물**

서울시 공식 심야버스 정류소·노선 순서 정적 자료를 이용해 심야 이동 경로를 비교하는 웹 애플리케이션입니다. 현재 실행 모드는 하나뿐이며 `demo`/`official` 프로필을 구분하지 않습니다.

## 현재 데이터 범위

- 정류소·노선 순서: `data/nightbus_official.json`
- 자료 기준일: 2026-11-02
- 서울 심야버스 14개 노선, 정류소 순서 2,100건, 고유 정류소 1,490개
- 노선: N13, N15, N16, N26, N30, N31, N37, N51, N61, N62, N64, N72, N73, N75
- 노선별 첫차·막차·배차 범위 참고자료: `data/nightbus_service_windows.json`
- 일산동구청 및 일산 주변 역의 출발·도착 지점: `data/goyang_places.json`
- 실제 버스 노선 형상(선택 캐시): `data/bus_route_shapes.json`
- Windows Native 빌드용 JSON 헤더: `third_party/nlohmann/json.hpp`
- 공식 안내: https://news.seoul.go.kr/traffic/archives/27974

기본 그래프에는 공식 버스 연결과 350m 이내 정류소 사이 도보 환승이 들어갑니다. 웹의 기본 **버스·도보·따릉이·택시** 검색은 여기에 요청별 택시 직행과 가까운 따릉이 대여소를 연결합니다. 건대입구역1번출구 → 홍대입구역 5만 원 시연은 저장된 OSRM 자동차·자전거 도로 경로의 거리와 예상 시간을 사용하고, 따릉이 주행이 1시간을 넘으면 2시간권을 반영합니다. 도로 경로가 없는 검색은 택시와 따릉이의 이동 시간과 거리를 추정합니다.

도착지 유형에서 **집까지**를 고르고 `위도, 경도`를 붙여 넣으면 집까지의 도보를 포함해 경로를 비교합니다. 마지막 도보는 직선 거리로 추정하며, 결과에서 카카오맵의 실제 보행 길찾기를 열 수 있습니다.

## 최종 데모 빠른 실행

Windows에서는 프로젝트 루트의 `run_demo.cmd`를 더블클릭합니다. 런처가 Python 패키지와 C++ 탐색 엔진을 확인하고, 소스가 바뀌었거나 실행 파일이 없을 때만 빌드한 뒤 사전점검과 브라우저 실행을 이어서 수행합니다. 서버는 외부에 공개하지 않고 `http://127.0.0.1:5000`에서만 실행됩니다.

터미널에서는 다음 한 줄로 같습니다.

```powershell
python scripts/run_demo.py
```

API 키가 없어도 공식 정적 노선 기반 핵심 데모는 동작합니다. 실행 준비만 확인하려면 서버를 열지 않는 검사를 사용합니다.

```powershell
run_demo.cmd --check-only
python scripts/run_demo.py --check-only
```

필수 Python 패키지가 없다는 안내가 나오면 한 번만 설치합니다.

```powershell
python -m pip install -r requirements.txt
```

발표 시연 순서와 예상 결과, 옵션 및 문제 해결 방법은 `docs/DEMO_GUIDE.md`에 정리했습니다.

웹 화면에서 **건대입구 → 일산동구청 · 3만 원**을 누르면 예산 안에서 교통수단별 후보를 비교할 수 있습니다. **비교 교통수단**을 **버스·도보·택시**로 바꾸면 따릉이를 제외한 환승 경로를 확인할 수 있습니다. 카카오맵 연결 방법은 [데모 가이드](docs/DEMO_GUIDE.md#카카오맵-연결)에 있습니다.

### 전달용 ZIP 만들기

공식 데이터, 실행 엔진, 소스, 실행 가이드를 담은 제출용 ZIP을 만들 수 있습니다. API 키, 기존 사용자 결과, 테스트 파일은 번들에서 제외합니다.

```powershell
python scripts/build_demo_bundle.py
```

기본 결과는 `dist/NightWay-Demo-YYYYMMDD.zip`이며, 내부 `manifest.json`에 모든 포함 파일의 크기와 SHA-256이 기록됩니다. 기존 ZIP은 자동으로 덮어쓰지 않습니다. 이미 만든 ZIP의 무결성은 다음처럼 읽기 전용으로 다시 확인합니다.

```powershell
python scripts/build_demo_bundle.py --check dist/NightWay-Demo-20261201.zip
```

발표 직전에는 `--smoke`를 추가해 무결성뿐 아니라 임시 폴더에 푼 번들 자체의 빌드·사전점검까지 확인합니다. 임시 압축 해제본은 점검이 끝나면 자동으로 정리됩니다.

```powershell
python scripts/build_demo_bundle.py --check dist/NightWay-Demo-20261201.zip --smoke
```

## 개발자 수동 실행

CMake를 사용할 때도 저장소에 포함된 `third_party/nlohmann/json.hpp`를
자동으로 사용하므로 별도 다운로드 없이 Native 빌드할 수 있습니다.

```powershell
cmake -S . -B build-cmake
cmake --build build-cmake --config Release
```

기존의 직접 컴파일 방식도 그대로 사용할 수 있습니다.

WSL 빌드:

```powershell
wsl g++ -std=c++17 -O2 -Wall -Wextra -Wpedantic main.cpp src/graph.cpp src/dijkstra.cpp src/astar.cpp src/Loader.cpp src/taxi.cpp src/route_graph.cpp -o build/nightway
```

Windows Native g++로 직접 빌드할 때는 MinGW 런타임을 실행 PC에 따로 설치하지
않도록 다음 옵션을 추가합니다.

```powershell
g++ -std=c++17 -O2 -Wall -Wextra -Wpedantic -Ithird_party -static-libgcc -static-libstdc++ main.cpp src/graph.cpp src/dijkstra.cpp src/astar.cpp src/Loader.cpp src/taxi.cpp src/route_graph.cpp -o build/nightway.exe
```

웹 실행:

```powershell
$env:NIGHTWAY_BACKEND = "wsl"
python scripts/web_app.py
```

브라우저에서 `http://127.0.0.1:5000`을 열고 출발·도착 정류소나 장소를 검색해 선택합니다. `홍대입구`와 `숭례문`으로 서울 심야버스를, `홍대입구`와 `일산동구청`으로 고양 방면 택시를 비교할 수 있습니다.

서버 실행 후 `GET /api/health`는 탐색 엔진과 공식 버스 스냅샷의 핵심 준비 상태만 작은 JSON으로 반환합니다. 선택 기능인 노선 형상·실시간 도착정보가 없어도 핵심 탐색이 가능하면 HTTP 200이며, 엔진이나 공식 자료가 없으면 HTTP 503입니다. 인증키·실행 경로·저장 결과 ID는 응답에 포함하지 않습니다.

웹 API 요청 본문은 64KB로 제한하며 초과 요청도 JSON 413 오류로 닫습니다. 응답에는 MIME 스니핑·프레임 삽입·리퍼러·카메라·마이크·위치정보 사용을 제한하는 기본 보안 헤더가 적용됩니다.

공식 데이터 상태 패널은 서버가 선택한 Native 또는 WSL 탐색 실행 파일이 실제로 존재하는지 실행 전 확인합니다. 엔진이나 WSL이 없으면 경로 버튼을 비활성화해 요청 후 실패하는 상황을 막습니다. 정류소 자료 기준일에는 서버 현재 날짜 기준 경과일도 함께 표시합니다.

서버를 열기 전 같은 진단을 터미널에서 읽기 전용으로 실행할 수 있습니다. 핵심 엔진·공식 버스 자료가 준비되지 않으면 실패 코드로 끝나며, 노선 형상과 실시간 도착정보는 기본적으로 경고만 표시합니다.

```powershell
python scripts/preflight.py
python scripts/preflight.py --json
```

배포 환경에서 선택 연동까지 반드시 요구할 때만 필수 옵션을 사용합니다.

```powershell
python scripts/preflight.py --require-route-shapes --require-live-arrivals --require-artifacts-clean
```

저장 결과 감사는 개별 ID를 사전점검 JSON에 노출하지 않고 정상·손상·미완료·임시 결과 수만 집계합니다. 자세한 문제 목록과 전체 요약은 다음 읽기 전용 명령으로 확인합니다.

```powershell
python scripts/manage_route_artifacts.py --summary-only
python scripts/manage_route_artifacts.py --problems-only
```

보관·복구는 명시한 결과 ID만 프로젝트 내부 보관 폴더로 이동하며 기본값은 dry-run입니다. 여러 ID를 한 번에 적용하다 중간 단계가 실패하면 이미 이동한 결과도 원위치로 되돌립니다. 영구 삭제는 하지 않습니다.

```powershell
python scripts/manage_route_artifacts.py --archive ROUTE_ID --older-than-days 30
python scripts/manage_route_artifacts.py --archive ROUTE_ID --older-than-days 30 --apply
python scripts/manage_route_artifacts.py --restore ROUTE_ID --apply
```

### 실시간 도착정보 선택 연결

서울시 버스도착 정보 조회 API 키가 있으면 추천 경로의 실제 탑승 정류소에서 노선별 첫 번째·두 번째 도착예정 차량을 출발 전에 확인할 수 있습니다. 키는 브라우저 응답에 포함하지 않고 Flask 서버에서만 사용합니다.

```powershell
$env:SEOUL_BUS_API_KEY = "발급받은 서비스 키"
$env:NIGHTWAY_ALLOW_INSECURE_BUS_API = "1"
python scripts/web_app.py
```

서울시 공식 활용가이드의 기본 주소는 HTTP이므로 서비스 키가 암호화되지 않은 채 전송될 수 있습니다. `NIGHTWAY_ALLOW_INSECURE_BUS_API=1`은 이 위험을 확인한 경우에만 설정합니다. 검증한 HTTPS 엔드포인트가 있다면 `NIGHTWAY_SEOUL_BUS_ARRIVAL_URL`로 지정할 수 있습니다. API 키가 없거나 제공기관 조회가 실패해도 정적 경로 탐색은 그대로 사용할 수 있습니다.

서버는 결과 응답에 키 값이 아닌 `ready`, `key-missing`, `insecure-blocked` 준비 상태만 포함합니다. 키가 없거나 HTTP 안전 확인이 끝나지 않은 경우 결과 화면은 실패할 버튼을 노출하지 않고 필요한 서버 설정과 정적 경로 이용 가능 여부를 안내합니다.

실시간 도착값은 출발 전 참고 표시입니다. 첫 버스 조회 시 현재 위치에서 탑승 정류장까지 걸리는 시간을 고려해 `예상 대기 + 대기 포함 참고 총시간`을 보여주지만 저장된 경로 총시간과 추천 순위는 바꾸지 않습니다. 같은 정류소·노선의 반복 조회는 서버에서 20초 동안 재사용해 제공기관 호출량을 줄이고, 화면에 캐시 여부와 조회 경과 시간을 함께 표시합니다.

API 키를 연결한 뒤에는 N13 강남역과 N51 홍대입구역 대표 응답을 읽기 전용으로 현장 검증할 수 있습니다. 한 노선이라도 호출에 실패하거나 현재 도착예정 차량이 없어 차량 필드를 확인하지 못하면 성공 코드로 처리하지 않습니다.

```powershell
python scripts/verify_live_arrivals.py
python scripts/verify_live_arrivals.py --json
```

JSON 보고서는 예상 초·남은 정류소 수·막차/도착 상태와 각 필드의 존재 여부만 기록합니다. API 키, 제공기관 XML, 안내문 원문, 차량 ID와 차량번호는 출력하거나 파일로 저장하지 않습니다. 대표 정류소는 현재 공식 스냅샷의 노선 ID·정류소 ID·순번으로 매번 다시 확인합니다.

제공기관 오류 메시지가 인증키를 그대로 또는 URL 인코딩해 되돌려 보내는 경우도 서버 어댑터와 최종 웹·검증 보고서 출력 경계에서 다시 마스킹합니다. `serviceKey=...`와 `SEOUL_BUS_API_KEY=...` 형태도 값만 제거합니다.

### 노선별 당일 운행정보 읽기 전용 검증

서울시 버스노선 기본정보 API의 노선별 당일 첫차·막차·배차간격 응답을 N13·N51 대상으로 읽기 전용 검증할 수 있습니다. 실시간 도착정보와 같은 키 및 HTTP 안전 확인을 사용하며, 검증한 HTTPS 엔드포인트가 있으면 `NIGHTWAY_SEOUL_BUS_ROUTE_INFO_URL`로 재정의합니다.

```powershell
python scripts/verify_route_service.py
python scripts/verify_route_service.py --json
```

이 값은 노선 전체 수준의 당일 참고정보입니다. 방향별·정류소별 정확한 출발시각, 요일 구분과 공휴일 적용 여부를 뜻하지 않으며 경로 탐색, 예상 대기시간, 후보 순위에는 사용하지 않습니다. API 키가 없으면 외부 호출 없이 미설정 상태로 종료합니다.

### 실제 버스 노선 형상 선택 연결

같은 서울시 API 키로 `노선경로목록조회`의 WGS84 좌표를 검증해 온라인 지도에 표시할 수 있습니다. 먼저 전체 14개 노선을 가져와 정류소 순서·거리 일치율을 검사하는 읽기 전용 실행을 합니다.

```powershell
$env:SEOUL_BUS_API_KEY = "발급받은 서비스 키"
$env:NIGHTWAY_ALLOW_INSECURE_BUS_API = "1"
python scripts/update_bus_route_shapes.py
```

검증 결과가 정상일 때만 저장합니다. 기존 캐시가 있으면 정확한 원본 바이트를 `data/bus_shape_archive`에 보관한 뒤 원자적으로 교체합니다.

```powershell
python scripts/update_bus_route_shapes.py --apply
python scripts/update_bus_route_shapes.py --check
```

캐시는 현재 `nightbus_official.json`과 노선 집합·정류소 순서·기준일이 모두 같아야 사용됩니다. 공식 형상이 없는 구간은 도로 지도·위성사진에 정류소를 표시하고, 카카오맵에서는 정류소 사이를 참고용 점선으로 잇습니다. 공식 노선 형상은 지도 표시 전용이며 탐색 거리·시간·요금·추천 순위에는 영향을 주지 않습니다. HTTPS 엔드포인트가 확인되면 `NIGHTWAY_SEOUL_BUS_ROUTE_PATH_URL`로 재정의할 수 있습니다.

온라인 지도는 확인한 도로 경로를 사용합니다. 공개 지점 사이의 택시·도보·따릉이 구간은 수단별 도로망으로 조회하며, 새 택시 추천은 조회에 성공하면 해당 거리와 시간으로 요금을 추정합니다. 지도 생성 중에 조회한 선은 저장된 추천의 시간·요금·순위를 바꾸지 않습니다. 도로선을 확보하지 못한 구간과 개인 집 위치 구간은 지도에 위치만 표시합니다. `NIGHTWAY_LIVE_ROADS=0`으로 공개 도로망 조회를 끌 수 있습니다.

CLI 예시:

```powershell
wsl ./build/nightway SEOUL_STOP_113000414 SEOUL_STOP_101000028 40000 30 output/results.json
```

## 결과 해석

NightWay는 Dijkstra, A*, ALT 결과와 비용·시간 Pareto 후보를 비교합니다. 버스 요금은 현재 탑승별 2,500원으로 계산하며 같은 노선을 계속 타는 구간에는 중복 과금하지 않습니다.

결과 후보 카드와 상세표에는 총비용·총시간뿐 아니라 도보 시간, 새 버스 탑승 횟수, 첫 탑승을 제외한 환승 횟수를 함께 표시합니다. 단계별 안내를 복사할 때도 같은 부담 지표가 포함됩니다. 이 값은 엔진이 검증한 `busBoardings`, `totalWalkTime`, `bikeRentals`를 사용하며 과거 결과에 해당 합계가 없으면 검증된 단계 배열에서 다시 계산합니다.

예산은 단순 표시값이 아니라 모든 탐색의 상한으로 적용됩니다. 새 결과에는 같은 최대 도보 조건에서의 최소 필요 비용, 현재 예산 부족액, 예산 안에서 가장 빠른 경로의 비용과 남는 예산이 기록됩니다. 화면은 이를 이용해 `예산 내 최단시간 추천`을 먼저 보여 주며, 경로가 없을 때도 최소 비용이 확인되면 부족한 금액을 안내합니다.

예산 변화가 결과를 바꾸는 공식 데이터 예시는 `지하철2호선강남역`(121000011)에서 `동대문역.흥인지문`(100000365)까지입니다. 최대 도보 30분일 때 2,499원은 최소 비용보다 1원 부족하고, 2,500원에서는 2,500원·47분 후보 하나, 5,000원에서는 2,500원·47분과 5,000원·40분 후보가 함께 나옵니다.

새 경로 결과에는 사용한 공식 버스 JSON 원본 바이트의 64비트 FNV-1a 지문, 기준일, 노선 수와 정류소 순서 건수를 기록합니다. 웹은 결과를 공개하기 전에 현재 스냅샷과 지문이 정확히 같은지 확인하고, 자료 교체 뒤 불일치한 저장 결과는 409로 거부합니다. 지문 도입 전 과거 결과는 열 수 있지만 화면과 복사 안내에 일치 여부 미확인 경고를 표시합니다.

현재 실사용 범위는 “공식 정류소와 노선 순서를 이용한 경로 후보 확인”입니다. 다음 정보는 아직 실제 출발 판단에 사용할 수 없습니다.

- 정류소별 실시간 도착정보를 반영한 경로 재계산
- 날짜·요일·공휴일별 실제 운행 여부
- 정류소 간 실제 소요시간과 교통 지연
- 정확한 환승 할인
- 방향별 정류소 첫차·막차 시각

정류소 간 시간은 추정값이며, 노선 전체 첫차·막차·배차 범위는 화면에서 참고용으로만 보여주고 대기시간 계산에는 사용하지 않습니다. 서울 버스 도착정보 OpenAPI는 인증키가 필요한 공식 서비스이므로 키와 현재 명세가 확인되기 전까지 값을 임의 생성하지 않습니다.

## 데이터 교체와 검사

`NIGHTWAY_BUS_DATA`는 같은 검증 스키마의 다른 공식 파일을 시험하거나 배포할 때만 사용하는 경로 재정의입니다. 예전 `NIGHTWAY_GRAPH_PROFILE` 환경변수는 더 이상 사용하지 않습니다.

새 서울시 노선별 정류소 XLSX/CSV는 먼저 읽기 전용으로 비교합니다. 파일명에 `YYYYMMDD`가 없으면 `--source-date YYYY-MM-DD`를 추가합니다.

```powershell
python scripts/update_bus_snapshot.py ".tmp/서울시버스노선별정류소정보(20261201).xlsx"
```

보고서가 `ready`일 때만 명시적으로 교체합니다. 현재 JSON의 정확한 원본 바이트는 `data/bus_snapshot_archive`에 먼저 보관됩니다.

```powershell
python scripts/update_bus_snapshot.py ".tmp/서울시버스노선별정류소정보(20261201).xlsx" --apply
```

기본 안전장치는 미래·동일·과거 기준일의 변경본, 노선 추가·삭제, 20%를 넘는 정차 순서 변경, 서울 열린데이터광장이 아닌 출처를 차단합니다. 예외 허용 옵션은 각 위험을 확인한 경우에만 사용합니다. 교체 후 내용이 후보와 다르면 원본 바이트를 즉시 복구합니다. 이전 백업으로 되돌릴 때도 현재본을 한 번 더 보관합니다.

```powershell
python scripts/update_bus_snapshot.py --restore data/bus_snapshot_archive/nightbus_official_before_YYYYMMDD_HASH.json
python scripts/update_bus_snapshot.py --restore data/bus_snapshot_archive/nightbus_official_before_YYYYMMDD_HASH.json --apply
```

전체 검사:

```powershell
python scripts/check.py --backend wsl --integration
```

공식 자료 일치 검사:

```powershell
python scripts/service_window_validation.py
```
