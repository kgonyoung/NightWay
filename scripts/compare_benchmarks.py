"""Compare verified benchmark artifacts without executing searches again."""
from __future__ import annotations
import argparse
import json
import math
from pathlib import Path
import sys
from benchmark import ROOT, LABELS, report_methods, validate_and_summarize, atomic_write, md_text


def compare(before,after):
    for report in (before,after):
        cases=[entry["query"] for entry in report["cases"]]
        validate_and_summarize(report,cases,report["repeats"],report["warmups"])
        if report.get("provenance",{}).get("freshlyBuilt") is not True:
            raise ValueError("비교 보고서는 각각 --build로 새로 빌드한 결과여야 합니다.")
    if (before["repeats"],before["warmups"])!=(after["repeats"],after["warmups"]):
        raise ValueError("반복·워밍업 수가 서로 다릅니다.")
    if report_methods(before)!=report_methods(after):
        raise ValueError("비교 알고리즘 구성이 다릅니다. 같은 실험 버전으로 다시 측정하세요.")
    if before["schemaVersion"]==2 and any(before["alt"][key]!=after["alt"][key]
        for key in ("objective","landmarks","distanceTableBytes","reusedAcrossQueries")):
        raise ValueError("ALT 기준점·거리 표 구성이 다릅니다.")
    for key in ("cases","nightbus","bikes"):
        first=before["provenance"].get("sha256",{}).get(key)
        second=after["provenance"].get("sha256",{}).get(key)
        if not isinstance(first,str) or len(first)!=64 or first!=second:
            raise ValueError("입력 해시가 서로 다르거나 없습니다: "+key)
    for key in ("backend","buildFlags","runnerOS"):
        if before["provenance"].get(key)!=after["provenance"].get(key):
            raise ValueError("실험 환경·빌드 조건이 다릅니다: "+key)
    for key in ("compiler","version","os","cppStandard","optimizationMacro"):
        if before["compiler"].get(key)!=after["compiler"].get(key):
            raise ValueError("컴파일러 설정이 다릅니다: "+key)
    if any(before["graph"][key]!=after["graph"][key] for key in ("nodes","edges")) or not math.isclose(
            before["graph"]["minimumMinutesPerKm"],after["graph"]["minimumMinutesPerKm"],rel_tol=1e-12,abs_tol=1e-12):
        raise ValueError("그래프 크기 또는 휴리스틱 안전 하한이 달라졌습니다.")
    if len(before["cases"])!=len(after["cases"]): raise ValueError("실험 사례 수가 다릅니다.")
    differences=[]
    for first,second in zip(before["cases"],after["cases"]):
        if first["query"]!=second["query"]: raise ValueError("실험 조건이 다릅니다.")
        entry={"query":first["query"],"methods":{}}
        for name in report_methods(before):
            a=first["methods"][name]; b=second["methods"][name]
            if a["outcome"]!=b["outcome"]: raise ValueError("경로 결과가 달라졌습니다: "+name)
            for field in ("expandedLabels","generatedLabels"):
                if {s[field] for s in a["samples"]}!={s[field] for s in b["samples"]}:
                    raise ValueError("탐색량이 달라졌습니다: "+name)
            old=a["summary"]["wallNs"]["median"]; new=b["summary"]["wallNs"]["median"]
            entry["methods"][name]={"beforeWallMedianNs":old,"afterWallMedianNs":new,
                "changePercent":(new-old)*100/old if old else None,
                "beforeSetupMedianUs":a["summary"]["heuristicSetupUs"]["median"],
                "afterSetupMedianUs":b["summary"]["heuristicSetupUs"]["median"],
                "expandedLabels":a["summary"]["expandedLabels"]["median"]}
        differences.append(entry)
    old_sources=before["provenance"].get("sourceSha256",{}); new_sources=after["provenance"].get("sourceSha256",{})
    return {"schemaVersion":1,"verifiedSameQueriesOutcomesAndExpansion":True,
            "beforeRecordedAt":before["recordedAt"],"afterRecordedAt":after["recordedAt"],
            "beforeBinarySha256":before["provenance"]["sha256"]["binary"],
            "afterBinarySha256":after["provenance"]["sha256"]["binary"],
            "changedSources":[name for name in sorted(set(old_sources)|set(new_sources)) if old_sources.get(name)!=new_sources.get(name)],
            "cases":differences}


def markdown(comparison):
    rows=["# NightWay 휴리스틱 준비 비용 개선 전후", "",
          "입력 자료·사례 해시, 반복 조건·빌드 설정, 그래프 크기·안전 하한이 같음을 확인했다. "
          "모든 방법의 구간 결과와 확장/생성 라벨 수가 유지되었다.","",
          "표는 이번 두 실험의 전체 호출 중앙값 비교다. 음수 변화율은 이번 측정에서 감소했음을 뜻한다. "
          "운영체제·CPU·백그라운드 상태가 달라질 수 있으며 인과관계나 보편적인 속도 개선을 증명하는 통계 검정은 아니다.","",
          "| 사례 | 방법 | 개선 전 µs | 개선 후 µs | 변화율 | 준비 전→후 µs | 확장 라벨 |","|---|---|---:|---:|---:|---:|---:|"]
    for entry in comparison["cases"]:
        for name in entry["methods"]:
            item=entry["methods"][name]; percentage="미정" if item["changePercent"] is None else f"{item['changePercent']:+.1f}%"
            label=md_text(entry["query"]["id"])
            rows.append(f"| {label} | {LABELS[name]} | {item['beforeWallMedianNs']/1000:.2f} | "
                        f"{item['afterWallMedianNs']/1000:.2f} | {percentage} | "
                        f"{item['beforeSetupMedianUs']:.0f} → {item['afterSetupMedianUs']:.0f} | {item['expandedLabels']:.0f} |")
    rows += ["", "0µs 준비는 1µs 미만일 수 있다. 그래프 생성 시 하한 갱신 비용은 별도 각 실험 JSON의 constructionUs에 기록했다. "
             "서로 다른 시각의 한 번짜리 그래프 구성 시간만으로 구성 비용의 변화율을 판단하지 않는다.","",
             "변경된 C++ 소스: "+", ".join(comparison["changedSources"]),"",
             "실제 도로·운행·대기 시간을 반영한 성능은 아니다. 원시 표본과 입력/실행 파일 해시는 원본 실험 JSON에 보존한다.",""]
    return "\n".join(rows)


def main(argv=None):
    parser=argparse.ArgumentParser(description="동일 결과를 유지한 반복 실험의 전후 비교")
    parser.add_argument("before"); parser.add_argument("after")
    parser.add_argument("--output",default="output/benchmarks/comparison_latest.md")
    args=parser.parse_args(argv)
    try:
        before=(ROOT/args.before).resolve(); after=(ROOT/args.after).resolve()
        output=(ROOT/args.output).resolve(); output.relative_to(ROOT/"output")
        if output.suffix!=".md" or output in (before,after) or output.with_suffix(".json") in (before,after):
            raise ValueError("실험 원본과 다른 output 아래의 .md 출력 경로가 필요합니다.")
        result=compare(json.loads(before.read_text(encoding="utf-8")),json.loads(after.read_text(encoding="utf-8")))
        atomic_write(output.with_suffix(".json"),json.dumps(result,ensure_ascii=False,indent=2,allow_nan=False)+"\n")
        atomic_write(output,markdown(result)); print(f"동일성 검증을 통과한 비교 저장: {output}")
        return 0
    except (OSError,ValueError,KeyError,TypeError) as error:
        print(f"비교 실패: {error}",file=sys.stderr); return 1


if __name__=="__main__": raise SystemExit(main())
