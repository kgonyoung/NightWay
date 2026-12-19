# NightWay Native 실행 안정화 2026-12-07

## 이어서 확인한 상태

- 저장소에는 Git 메타데이터가 없어 중단된 작업의 diff는 복원할 수 없었다.
- 최신 변경은 Windows Native 런처·CMake·최종 데모 실행 경로에 모여 있었다.
- Node 기반 공식 UI 렌더링 35개, 오프라인 지도 전환 8개, 자동완성 24개가 통과했다.
- 현재 개발 환경에서는 Python 실행 파일이 PATH에 없었고 WSL이 `E_ACCESSDENIED`로 시작되지 않아 C++ 재빌드·통합 회귀검사는 실행하지 못했다. Python 3.10 절대 경로로 Python 회귀검사는 실행했다.
- 기존 `build/nightway.exe`는 실행 시 `0xC0000135`로 종료되어 MinGW 런타임 DLL 의존성이 확인됐다.

## 이번 보강

- CMake가 시스템 `nlohmann_json` 패키지를 찾지 못해도 저장소의 `third_party/nlohmann/json.hpp`를 사용하도록 바꿨다. CMake 구성 중 네트워크 다운로드를 시도하지 않는다.
- Windows Native g++ 런처와 MinGW CMake 빌드에 `-static-libgcc`, `-static-libstdc++`를 적용했다.
- README와 데모 가이드에 오프라인 CMake 구성 및 Native 재빌드 방법을 기록했다.
- 런처 테스트에 Windows Native 정적 런타임 플래그 검사를 추가했다.
- Native 사전점검이 파일 존재만 확인하지 않고 실제 실행 probe를 수행해 DLL 누락을 `missing-runtime`으로 보고하도록 했다.
- ZIP manifest에 파일 mtime을 기록해 번들 추출 뒤 파일 시각이 1초 어긋나는 플래키 검사를 제거했다.

## 최종 검증

- Python 전체 회귀: 219개 통과, 14개 C++ 통합 테스트는 새 빌드가 없어 건너뜀.
- JavaScript 공식 UI: 35개, 오프라인 지도 전환: 8개, 자동완성: 24개 통과.
- 현재 Native 실행 파일은 `run_demo.py --backend native --check-only`에서 런타임 DLL 누락을 정확히 실패 처리한다.

## 다음 확인

Python과 WSL이 복구되면 아래 순서로 실제 빌드와 통합 검사를 다시 실행한다.

```powershell
python scripts/check.py --build --backend native --integration
python scripts/run_demo.py --backend native --rebuild --check-only
```

그 뒤 새 `build/nightway.exe`를 다른 Windows PC에서 실행해 DLL 누락 없이 시작되는지 확인한다.
