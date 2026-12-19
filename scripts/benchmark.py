"""Offline, in-process algorithm benchmark with verified outcomes and provenance.

python scripts/benchmark.py --build --backend wsl
"""
from __future__ import annotations
import argparse
from datetime import datetime, timezone
import hashlib
import html
import json
import math
import os
from pathlib import Path
import platform
import statistics
import subprocess
import sys
import tempfile

import check
from data_validation import array, count, number, record, text

ROOT=Path(__file__).resolve().parents[1]
METHODS=("dijkstra_cost","dijkstra_time","astar_cost","astar_time","pareto")
ALT_METHODS=(*METHODS,"alt_time")
FIELDS=("wallNs","engineUs","heuristicSetupUs","expandedLabels","generatedLabels")
LABELS={"dijkstra_cost":"Dijkstra 비용","dijkstra_time":"Dijkstra 시간",
        "astar_cost":"A* 비용","astar_time":"A* 시간","pareto":"Pareto 전체","alt_time":"ALT 시간"}


def report_methods(report):
    return ALT_METHODS if report.get("schemaVersion")==2 else METHODS


def load_cases(path):
    data=json.loads(Path(path).read_text(encoding="utf-8"))
    record(data,"benchmark config")
    cases=array(data.get("cases"),"cases")
    if not 1<=len(cases)<=100: raise ValueError("실험 사례는 1~100개여야 합니다.")
    ids=set()
    for case in cases:
        record(case,"case")
        id=text(case.get("id"),"case.id")
        if id in ids: raise ValueError("중복 실험 사례 ID")
        ids.add(id)
        for key in ("start","end"): text(case.get(key),"case."+key)
        for key in ("budget","maxWalk"): count(case.get(key),"case."+key)
    return cases


def summarize(values):
    if not values or any(number(value,"sample")<0 for value in values):
        raise ValueError("유한한 0 이상 측정값이 필요합니다.")
    ordered=sorted(values)
    return {"count":len(values),"min":ordered[0],"median":statistics.median(values),
            "mean":statistics.fmean(values),"p95":ordered[math.ceil(.95*len(ordered))-1],"max":ordered[-1]}


def validate_and_summarize(report, cases, repeats, warmups):
    record(report,"benchmark result")
    if type(report.get("schemaVersion")) is not int or report["schemaVersion"] not in (1,2) or type(report.get("prototype")) is not bool:
        raise ValueError("실험 결과 버전/데이터 성격 표시 오류")
    if count(report.get("repeats"),"repeats")!=repeats or count(report.get("warmups"),"warmups")!=warmups:
        raise ValueError("요청한 반복·워밍업 수와 결과가 다릅니다.")
    graph=record(report.get("graph"),"graph")
    for field in ("nodes","edges","constructionUs"): count(graph.get(field),"graph."+field)
    if number(graph.get("minimumMinutesPerKm"),"graph.minimumMinutesPerKm")<0:
        raise ValueError("휴리스틱 하한은 음수가 될 수 없습니다.")
    record(report.get("compiler"),"compiler")
    names=report_methods(report)
    if report["schemaVersion"]==2:
        alt=record(report.get("alt"),"alt")
        landmarks=array(alt.get("landmarks"),"alt.landmarks")
        for id in landmarks: text(id,"alt.landmark")
        if len(set(landmarks))!=len(landmarks) or len(landmarks)>graph["nodes"]:
            raise ValueError("ALT 기준점은 중복 없는 그래프 노드여야 합니다.")
        for key in ("preprocessingUs","distanceTableBytes"): count(alt.get(key),"alt."+key)
        if alt["distanceTableBytes"]!=len(landmarks)*graph["nodes"]*2*8:
            raise ValueError("ALT 거리 표 크기가 노드·기준점 수와 다릅니다.")
        if alt.get("objective")!="time" or alt.get("reusedAcrossQueries") is not True:
            raise ValueError("ALT 시간 기준·전처리 재사용 표시가 필요합니다.")
    returned=array(report.get("cases"),"result.cases")
    if len(returned)!=len(cases): raise ValueError("사례 수가 결과와 다릅니다.")
    for expected,case in zip(cases,returned):
        record(case,"case result")
        if case.get("query")!=expected or case.get("verified") is not True:
            raise ValueError("실험 조건 또는 정확성 검증 표시가 다릅니다.")
        methods=record(case.get("methods"),"methods")
        if set(methods)!=set(names): raise ValueError("비교 알고리즘이 누락되었습니다.")
        outcomes={}
        for name in names:
            result=record(methods[name],"method result")
            samples=array(result.get("samples"),"samples")
            if len(samples)!=repeats: raise ValueError("측정 표본 수가 반복 횟수와 다릅니다.")
            for round,sample in enumerate(samples):
                record(sample,"sample")
                if type(sample.get("round")) is not int or sample["round"]!=round:
                    raise ValueError("측정 회차가 중복되거나 누락되었습니다.")
                index=names.index(name)
                if type(sample.get("orderPosition")) is not int or sample["orderPosition"]!=(index-round-warmups)%len(names):
                    raise ValueError("알고리즘 순환 실행 순서가 올바르지 않습니다.")
                for field in FIELDS:
                    if type(sample.get(field)) is not int or not 0<=sample[field]<=2**63-1:
                        raise ValueError("측정값은 0 이상의 정수여야 합니다.")
                if sample["heuristicSetupUs"]>sample["engineUs"] or sample["expandedLabels"]>sample["generatedLabels"]:
                    raise ValueError("휴리스틱 준비/탐색 통계가 모순됩니다.")
                if name not in ("astar_time","alt_time") and sample["heuristicSetupUs"]!=0:
                    raise ValueError("휴리스틱을 준비하지 않는 방법에 준비 시간이 기록되었습니다.")
            outcome=array(result.get("outcome"),"outcome")
            pairs=[]
            for path in outcome:
                record(path,"outcome path")
                pairs.append((count(path.get("cost"),"outcome.cost"),count(path.get("time"),"outcome.time")))
                array(path.get("steps"),"outcome.steps")
            outcomes[name]=pairs
            result["summary"]={field:summarize([sample[field] for sample in samples]) for field in FIELDS}
        frontier=outcomes["pareto"]
        if frontier!=sorted(set(frontier)) or any(a[0]>=b[0] or a[1]<=b[1] for a,b in zip(frontier,frontier[1:])):
            raise ValueError("Pareto 후보에 중복·지배 관계가 있습니다.")
        cheapest=[min(frontier)] if frontier else []
        fastest=[min(frontier,key=lambda pair:(pair[1],pair[0]))] if frontier else []
        if any(outcomes[name]!=(fastest if name.endswith("time") else cheapest) for name in names if name!="pareto"):
            raise ValueError("Dijkstra/A*/ALT의 목표별 결과와 Pareto 후보가 일치하지 않습니다.")
    return report


def file_hash(path):
    digest=hashlib.sha256()
    with Path(path).open("rb") as file:
        for chunk in iter(lambda:file.read(1024*1024),b""): digest.update(chunk)
    return digest.hexdigest()


def engine_path(path,backend):
    path=Path(path).resolve()
    if backend=="wsl" and platform.system()=="Windows":
        if len(path.drive)!=2 or path.drive[1]!=":": raise ValueError("WSL은 드라이브 경로가 필요합니다.")
        return "/mnt/"+path.drive[0].lower()+"/"+"/".join(path.parts[1:])
    return str(path)


def atomic_write(path,content):
    path=Path(path); path.parent.mkdir(parents=True,exist_ok=True)
    temporary=None
    try:
        with tempfile.NamedTemporaryFile("w",encoding="utf-8",dir=path.parent,prefix="benchmark-",suffix=".tmp",delete=False) as file:
            temporary=Path(file.name); file.write(content); file.flush(); os.fsync(file.fileno())
        temporary.replace(path)
    finally:
        if temporary and temporary.exists(): temporary.unlink()


def md_text(value):
    value=html.escape(str(value)).replace("\n"," ").replace("\r"," ")
    for special in ("\\","|","[","]","*","_","#","`"):
        value=value.replace(special,"\\"+special)
    return value


def markdown(report):
    rows=["# NightWay 반복 성능 비교", "",f"측정시각(UTC): {report['recordedAt']}","",
          f"{'프로토타입' if report['prototype'] else '공식 정적 데이터'} 그래프: {report['graph']['nodes']}개 노드, {report['graph']['edges']}개 간선. "
          f"각 사례·방법 {report['repeats']}회 측정, {report['warmups']}회 워밍업 제외.","",
          "그래프는 한 번만 만들고 같은 C++ 프로세스 안에서 반복한다. 회차마다 실행 순서를 순환한다. "
          "전체 호출 시간은 함수 반환과 내부 자료 정리를 포함한다. JSON 변환, 파일 입출력, 프로세스/WSL 시작은 제외한다. "
          "엔진 내부 시간에는 휴리스틱 준비가 포함되며, 정렬·반환 이후 정리는 제외된다.","",
          "p95는 정렬 표본의 ceil(0.95×표본 수)번째 값이다. 짧은 실험의 마이크로초 차이로 일반적인 우열을 보장하지 않는다.","",
          "Dijkstra·A*의 비용/시간 최소 결과를 완전 Pareto 결과와 비교했다. 같은 엔진의 교차 확인이며 독립 정답 증명은 아니다. "
          "별도 회귀 검사의 독립 완전 열거 oracle을 함께 사용한다.","",
          "실제 도로·운행·대기·현재 자전거 재고를 검증한 실험이 아니다. 비용 기준 A*는 안전한 h=0이어서 Dijkstra와 같은 탐색 순서를 쓴다.",""]
    if report["schemaVersion"]==2:
        alt=report["alt"]
        rows += ["## ALT 준비 비용", "",f"기준점: {', '.join(md_text(id) for id in alt['landmarks'])}.","",
                 f"최초 전처리 {alt['preprocessingUs']:,}µs, 거리 표 {alt['distanceTableBytes']:,}바이트. "
                 "거리 표 외 해시·문자열·컨테이너 메모리는 포함하지 않는다. 전처리는 그래프 구성 후 한 번 수행하고 모든 질의에 재사용한다. "
                 "아래 ALT 호출 시간에는 이 최초 전처리 비용이 포함되지 않는다. 일회성 CLI 검색의 총비용은 전처리를 더해야 한다.",""]
    for case in report["cases"]:
        query=case["query"]
        rows += [f"## {md_text(query['id'])}","",f"{md_text(query['start'])} → {md_text(query['end'])} · 예산 {query['budget']:,}원 · 도보 {query['maxWalk']}분", "",
                 "| 방법 | 결과 비용·시간 | 전체 호출 중앙값 µs | p95 µs | 휴리스틱 준비 중앙값 µs | 확장 라벨 중앙값 |", "|---|---|---:|---:|---:|---:|"]
        for name in report_methods(report):
            result=case["methods"][name]; summary=result["summary"]
            outcome=" / ".join(f"{p['cost']:,}원·{p['time']}분" for p in result["outcome"]) or "경로 없음"
            rows.append(f"| {LABELS[name]} | {outcome} | {summary['wallNs']['median']/1000:.2f} | "
                        f"{summary['wallNs']['p95']/1000:.2f} | {summary['heuristicSetupUs']['median']:.0f} | {summary['expandedLabels']['median']:.0f} |")
        d=case["methods"]["dijkstra_time"]["summary"]; a=case["methods"]["astar_time"]["summary"]
        rows += ["",f"시간 기준: A* 확장 라벨 {a['expandedLabels']['median']:.0f}, Dijkstra {d['expandedLabels']['median']:.0f}. "
                 f"A*/Dijkstra 전체 호출 중앙값 비율: {a['wallNs']['median']/d['wallNs']['median']:.3f}. "
                 "비율 1 미만이면 이번 측정에서는 A*가 빨랐다는 뜻이다.",""] if d['wallNs']['median']>0 else [""]
    rows += ["## 재현 정보", "",f"백엔드: {report['provenance']['backend']}. 새로 빌드함: {report['provenance']['freshlyBuilt']}.","",
             "원시 표본과 입력·실행 파일 SHA-256, 컴파일러 정보는 같은 이름의 JSON에 저장했다. "
             "재빌드하지 않은 실행 파일은 현재 소스와 일치한다는 보장이 없으므로 비교할 때 --build를 권장한다.",""]
    return "\n".join(rows)


def main(argv=None):
    parser=argparse.ArgumentParser(description="NightWay 오프라인 반복 성능 실험")
    parser.add_argument("--backend",choices=("auto","native","wsl"),default="auto")
    parser.add_argument("--build",action="store_true")
    parser.add_argument("--cases",default="data/benchmark_cases.json")
    parser.add_argument("--repeats",type=int,default=25)
    parser.add_argument("--warmups",type=int,default=3)
    parser.add_argument("--output",default="output/benchmarks/benchmark_latest.json")
    args=parser.parse_args(argv)
    try:
        if not 1<=args.repeats<=500 or not 0<=args.warmups<=50: raise ValueError("반복은 1~500회, 워밍업은 0~50회입니다.")
        cases_path=(ROOT/args.cases).resolve(); cases=load_cases(cases_path)
        output=(ROOT/args.output).resolve(); output.relative_to(ROOT/"output")
        if output.suffix!=".json": raise ValueError("프로젝트 안의 .json 출력 경로가 필요합니다.")
        backend=check.choose_backend(args.backend)
        prefix=["wsl"] if backend=="wsl" else []
        extension=".exe" if backend=="native" and platform.system()=="Windows" else ""
        binary=ROOT/"build"/("nightway_benchmark"+extension)
        source_files=sorted(set(check.TARGETS["nightway_benchmark"]+[
            "src/benchmark.h","src/data_validation.h","src/route_graph.h","src/graph.h","src/geo.h","src/search_core.h",
            "src/landmarks.h","src/alt.h","src/timetable.h",
            "src/mobility.h","src/fare.h","src/loader.h","src/taxi.h","src/dijkstra.h","src/pareto.h"]))
        source_hashes={path:file_hash(ROOT/path) for path in source_files}
        if args.build:
            binary.parent.mkdir(exist_ok=True)
            command=[*prefix,"g++","-std=c++17","-O2","-Wall","-Wextra","-Wpedantic",
                     *check.TARGETS["nightway_benchmark"],"-o",str(binary.relative_to(ROOT).as_posix())]
            if not check.run("build benchmark",command): return 1
        if not binary.is_file(): raise ValueError("실험 실행 파일이 없습니다. --build를 추가하세요.")
        inputs={"nightbus":ROOT/"data/nightbus_official.json","bikes":ROOT/"data/bike_stations.json",
                "cases":cases_path,"binary":binary}
        if output in inputs.values() or output.with_suffix(".md") in inputs.values(): raise ValueError("실험 입력을 출력으로 덮어쓸 수 없습니다.")
        before={name:file_hash(path) for name,path in inputs.items()}
        staging=ROOT/"output/benchmarks"; staging.mkdir(parents=True,exist_ok=True)
        with tempfile.TemporaryDirectory(prefix="benchmark-run-",dir=staging) as directory:
            raw=Path(directory)/"raw.json"
            command=[*prefix,engine_path(binary,backend),engine_path(cases_path,backend),str(args.repeats),str(args.warmups),engine_path(raw,backend)]
            result=subprocess.run(command,cwd=ROOT,text=True,encoding="utf-8",errors="replace",capture_output=True,timeout=180)
            print(result.stdout,end="")
            if result.returncode: raise ValueError("C++ 실험 실패: "+result.stderr[-1500:].strip())
            report=validate_and_summarize(json.loads(raw.read_text(encoding="utf-8")),cases,args.repeats,args.warmups)
        if before!={name:file_hash(path) for name,path in inputs.items()}: raise ValueError("실험 중 입력 또는 실행 파일이 변경되었습니다. 결과를 게시하지 않습니다.")
        if source_hashes!={path:file_hash(ROOT/path) for path in source_files}: raise ValueError("실험 중 소스가 변경되었습니다. 결과를 게시하지 않습니다.")
        report["recordedAt"]=datetime.now(timezone.utc).isoformat()
        report["provenance"]={"backend":backend,"freshlyBuilt":args.build,"runnerPython":platform.python_version(),
                              "runnerOS":platform.system(),"sha256":before,
                              "sourceSha256":source_hashes,
                              "buildFlags":["-std=c++17","-O2","-Wall","-Wextra","-Wpedantic"] if args.build else None}
        atomic_write(output,json.dumps(report,ensure_ascii=False,indent=2,allow_nan=False)+"\n")
        atomic_write(output.with_suffix(".md"),markdown(report))
        print(f"검증된 실험 저장: {output}\n설명 표: {output.with_suffix('.md')}")
        return 0
    except (OSError,ValueError,RuntimeError,subprocess.TimeoutExpired) as error:
        print(f"실험을 완료하지 못했습니다: {error}",file=sys.stderr)
        return 1


if __name__=="__main__": raise SystemExit(main())
