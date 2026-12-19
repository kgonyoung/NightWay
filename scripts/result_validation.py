"""Validate persisted routes before returning them to the UI or renderer.

This checks internal consistency, not real-world service/road availability.
Legacy reports may omit model metadata and step distances. Schema 2 output
requires explicit model fields, resources and coordinates.
"""
from __future__ import annotations
import math
import re
from datetime import date
from data_validation import array, count, number, record, text
from time_validation import validate_time_model, validate_path_timing


def validate_results(data):
    record(data,"results")
    version=data.get("schemaVersion",1)
    if type(version) is not int or version not in (1,2,3):
        raise ValueError("schemaVersion: 지원하지 않는 결과 형식")
    strict=version>=2
    query=record(data.get("query"),"query")
    for prefix in ("start","end"):
        text(query.get(prefix),"query."+prefix)
        text(query.get(prefix+"Name"),"query."+prefix+"Name")
    budget=count(query.get("budget"),"query.budget")
    max_walk=count(query.get("maxWalkTime"),"query.maxWalkTime")
    points={}
    if "sourceSnapshot" in data:
        snapshot = record(data.get("sourceSnapshot"), "sourceSnapshot")
        if snapshot.get("kind") != "official-bus-route-stops":
            raise ValueError("sourceSnapshot.kind: 공식 버스 스냅샷 형식이 필요합니다.")
        fingerprint = text(snapshot.get("fingerprint"), "sourceSnapshot.fingerprint")
        if not re.fullmatch(r"[0-9a-f]{16}", fingerprint):
            raise ValueError("sourceSnapshot.fingerprint: 16자리 소문자 16진수가 필요합니다.")
        source_date = snapshot.get("sourceDate")
        if source_date is not None:
            try:
                date.fromisoformat(text(source_date, "sourceSnapshot.sourceDate"))
            except ValueError as error:
                raise ValueError("sourceSnapshot.sourceDate: YYYY-MM-DD 형식이 필요합니다.") from error
        routes = count(snapshot.get("routes"), "sourceSnapshot.routes")
        stops = count(snapshot.get("stopOccurrences"), "sourceSnapshot.stopOccurrences")
        if routes <= 0 or stops < routes:
            raise ValueError("sourceSnapshot: 노선·정류소 건수가 올바르지 않습니다.")

    def remember(id, lat, lng):
        point=(number(lat,"latitude",90),number(lng,"longitude",180))
        if id in points and any(abs(a-b)>1e-9 for a,b in zip(points[id],point)):
            raise ValueError("같은 노드 ID의 좌표가 일치하지 않습니다.")
        points[id]=point

    for prefix in ("start","end"):
        if strict or prefix+"Lat" in query or prefix+"Lng" in query:
            remember(query[prefix],query.get(prefix+"Lat"),query.get(prefix+"Lng"))
    fare=record(data.get("fareModel",{}),"fareModel")
    bike=record(data.get("bikeModel",{}),"bikeModel")
    boarding_model=fare.get("version")=="bus-boarding-v1"
    rental_model=bike.get("version")=="station-rental-v1"
    if strict and not boarding_model:
        raise ValueError("schema 2: 버스 요금 모델 정보가 필요합니다.")
    if boarding_model and (strict or "busCharging" in fare):
        if fare.get("busCharging")!="per_boarding" or fare.get("transferDiscount") is not False:
            raise ValueError("bus-boarding-v1: 탑승별 과금·환승 할인 미반영 정보가 필요합니다.")
    if strict or "dataModel" in data:
        model=record(data.get("dataModel"),"dataModel")
        if "bikeSource" in model:
            text(model.get("bikeSource"),"dataModel.bikeSource")
        if model.get("bikeFetchedAt") is not None:
            text(model["bikeFetchedAt"],"dataModel.bikeFetchedAt")
        for field in ("prototype","estimatedTravelTimes","busWaitingTimeIncluded"):
            if type(model.get(field)) is not bool: raise ValueError("dataModel."+field+": 참·거짓 필요")
        for field in ("graphNodes","graphEdges"):
            count(model.get(field),"dataModel."+field)
        if "bikeStations" in model or "unknownReturnStations" in model:
            for field in ("bikeStations","unknownReturnStations"):
                count(model.get(field),"dataModel."+field)
            if model["unknownReturnStations"]>model["bikeStations"] or model["bikeStations"]>model["graphNodes"]:
                raise ValueError("dataModel: 대여소·반납 미확인·그래프 건수가 일치하지 않습니다.")
        if "sourceKind" in model:
            text(model.get("sourceKind"),"dataModel.sourceKind")
        services=array(model.get("syntheticServices"),"dataModel.syntheticServices")
        for service in services: text(service,"syntheticService")
        if len(set(services))!=len(services): raise ValueError("중복 시연 서비스 ID")
        if services and not model["prototype"]: raise ValueError("시연 서비스가 있으나 prototype 표시가 없습니다.")
    timing=validate_time_model(data) if version==3 else None
    if version!=3 and ("timeModel" in data or "departureTime" in query or "departureServiceMinute" in query
                      or data.get("dataModel",{}).get("busWaitingTimeIncluded") is True):
        raise ValueError("대기시간·출발시각 결과에는 schema 3 모델 정보가 필요합니다.")
    if rental_model:
        rental_fare=count(bike.get("rentalFare"),"bikeModel.rentalFare")
        handling=count(bike.get("handlingMinutesPerAction"),"bikeModel.handlingMinutesPerAction")
        max_ride=count(bike.get("maxRideMinutes"),"bikeModel.maxRideMinutes")
        ride_limits = {rental_fare: max_ride}
        if "extendedRentalFare" in bike or "extendedRideMinutes" in bike:
            extended_fare = count(bike.get("extendedRentalFare"), "bikeModel.extendedRentalFare")
            extended_ride = count(bike.get("extendedRideMinutes"), "bikeModel.extendedRideMinutes")
            if extended_fare <= rental_fare or extended_ride <= max_ride:
                raise ValueError("따릉이 장시간 이용권의 요금과 제한 시간이 올바르지 않습니다.")
            ride_limits[extended_fare] = extended_ride

    def validate_path(path):
        record(path,"path")
        text(path.get("label"),"path.label")
        text(path.get("algo"),"path.algo")
        total_cost=count(path.get("totalCost"),"path.totalCost")
        total_time=count(path.get("totalTime"),"path.totalTime")
        distance=number(path.get("totalDistance"),"path.totalDistance")
        if distance < 0: raise ValueError("totalDistance: 음수 거리")
        for field in ("visitedCount","elapsedUs"):
            if strict or field in path: count(path.get(field),field)
        cost=duration=walk=boardings=rentals=ride=0
        traveled=0.; all_distances=True; owned=False; active_bus=""; current=query["start"]
        steps=array(path.get("steps"),"path.steps")
        for step in steps:
            record(step,"step")
            for field in ("from","to","fromName","toName"):
                text(step.get(field),"step."+field)
            if step["from"] != current: raise ValueError("경로 단계가 연결되지 않습니다.")
            for prefix in ("from","to"):
                remember(step[prefix],step.get(prefix+"Lat"),step.get(prefix+"Lng"))
            current=step["to"]
            charge=count(step.get("cost"),"step.cost"); minutes=count(step.get("time"),"step.time")
            cost+=charge; duration+=minutes
            if strict or "distance" in step:
                km=number(step.get("distance"),"step.distance")
                if km < 0: raise ValueError("step.distance: 음수 거리")
                traveled+=km
            else: all_distances=False
            if "routingSource" in step or "geometry" in step:
                source=step.get("routingSource","")
                if not isinstance(source,str): raise ValueError("step.routingSource: 문자열 필요")
                geometry=step.get("geometry",[])
                if not isinstance(geometry,list): raise ValueError("step.geometry: 배열 필요")
                if bool(source) != bool(geometry):
                    raise ValueError("step.routingSource와 geometry는 함께 있어야 합니다.")
                if geometry and len(geometry)<2: raise ValueError("step.geometry: 좌표가 두 개 이상 필요")
                for point in geometry:
                    if not isinstance(point,list) or len(point)!=2:
                        raise ValueError("step.geometry: [위도, 경도] 좌표 필요")
                    lat=number(point[0],"step.geometry.lat"); lng=number(point[1],"step.geometry.lng")
                    if not -90<=lat<=90 or not -180<=lng<=180:
                        raise ValueError("step.geometry: 좌표 범위 오류")
            mode=step.get("mode")
            if mode not in ("도보","버스","택시","따릉이"):
                raise ValueError("step.mode: 지원하지 않는 이동수단")
            if strict or "routeId" in step:
                if not isinstance(step.get("routeId"),str): raise ValueError("step.routeId: 문자열 필요")
            action=step.get("bikeAction","")
            if action not in ("","대여","이동","반납") or (action and mode!="따릉이"):
                raise ValueError("step.bikeAction: 올바르지 않은 대여·이동·반납")
            if strict and "bikeAction" not in step: raise ValueError("step.bikeAction 누락")
            if mode=="도보":
                walk+=minutes
                if charge: raise ValueError("도보 단계에는 요금이 없어야 합니다.")
            route=step.get("routeId","")
            boarding=mode=="버스" and (not route or route!=active_bus)
            if boarding_model or "busBoarding" in step:
                if type(step.get("busBoarding")) is not bool or step["busBoarding"]!=boarding:
                    raise ValueError("버스 탑승 표시와 노선 상태가 일치하지 않습니다.")
                if boarding_model and mode=="버스" and not boarding and charge!=0:
                    raise ValueError("같은 버스 연속 탑승에 중복 과금되었습니다.")
            if boarding: boardings+=1
            active_bus=route if mode=="버스" else ""
            if rental_model:
                if mode!="따릉이":
                    if owned: raise ValueError("따릉이를 반납하기 전에 다른 이동수단으로 전환했습니다.")
                elif action=="대여":
                    if owned or step["from"]!=step["to"] or charge not in ride_limits or minutes!=handling:
                        raise ValueError("따릉이 대여 단계가 모델과 일치하지 않습니다.")
                    owned=True; ride=0; rentals+=1
                    ride_limit = ride_limits[charge]
                elif action=="이동":
                    ride+=minutes
                    if not owned or charge or ride>ride_limit:
                        raise ValueError("따릉이 이동 상태·요금·주행 제한이 올바르지 않습니다.")
                elif action=="반납":
                    if not owned or step["from"]!=step["to"] or charge or minutes!=handling:
                        raise ValueError("따릉이 반납 단계가 모델과 일치하지 않습니다.")
                    owned=False; ride=0
                else: raise ValueError("따릉이 단계에 대여·이동·반납 표시가 없습니다.")
            elif action=="대여": rentals+=1
        if current!=query["end"] or owned:
            raise ValueError("도착지 또는 따릉이 반납 상태가 올바르지 않습니다.")
        if (cost,duration)!=(total_cost,total_time):
            raise ValueError("단계별 비용·시간 합계가 결과 총합과 다릅니다.")
        if all_distances and not math.isclose(traveled,distance,rel_tol=1e-8,abs_tol=1e-8):
            raise ValueError("단계별 거리 합계가 결과 총합과 다릅니다.")
        if cost>budget or walk>max_walk: raise ValueError("예산 또는 도보 제한을 초과한 결과입니다.")
        for field,actual in (("totalWalkTime",walk),("busBoardings",boardings),("bikeRentals",rentals)):
            if strict or field in path:
                if count(path.get(field),field)!=actual: raise ValueError(field+": 단계별 집계와 다릅니다.")
        if timing: validate_path_timing(path,timing)

    paths=array(data.get("paths"),"paths")
    for path in paths: validate_path(path)
    additional=array(data.get("additionalPaths",[]),"additionalPaths")
    for path in additional: validate_path(path)

    if "routingModel" in data:
        model=record(data["routingModel"],"routingModel")
        if model.get("version")!="edge-route-cache-v1":
            raise ValueError("routingModel.version: 지원하지 않는 버전")
        routed=count(model.get("routedEdges"),"routingModel.routedEdges")
        mode_total=sum(count(model.get(field),"routingModel."+field)
                       for field in ("walkEdges","bikeEdges","taxiEdges"))
        if mode_total!=routed: raise ValueError("routingModel: 이동수단별 간선 수 불일치")
        if type(model.get("fallbackEdgesRemain")) is not bool:
            raise ValueError("routingModel.fallbackEdgesRemain: 참·거짓 필요")
        if "strictRoadCoverage" in model and type(model["strictRoadCoverage"]) is not bool:
            raise ValueError("routingModel.strictRoadCoverage: 참·거짓 필요")
        if "prunedFallbackEdges" in model:
            pruned=count(model["prunedFallbackEdges"],"routingModel.prunedFallbackEdges")
            if pruned and not model.get("strictRoadCoverage"):
                raise ValueError("routingModel: strict가 아닌데 제외된 간선이 있습니다.")
        for field in ("provider","generatedAt"):
            value=model.get(field)
            if value is not None and (not isinstance(value,str) or not value.strip()):
                raise ValueError("routingModel."+field+": 문자열 또는 null 필요")
        if routed and (not model.get("provider") or not model.get("generatedAt")):
            raise ValueError("routingModel: 실제 경로 간선에는 출처와 생성시각 필요")
    if additional or "altSearch" in data:
        alt=record(data.get("altSearch"),"altSearch")
        if alt.get("version")!="directed-time-landmarks-v1" or alt.get("objective")!="time":
            raise ValueError("ALT 시간 기준·모델 버전이 올바르지 않습니다.")
        for field in ("complete","verifiedAgainstDijkstra","preprocessingReusedAcrossQueries"):
            if type(alt.get(field)) is not bool: raise ValueError("altSearch."+field+": 참·거짓 필요")
        if not alt["complete"] or not alt["verifiedAgainstDijkstra"]:
            raise ValueError("ALT 정답 비교가 완료되지 않았습니다.")
        for field in ("preprocessingUs","distanceTableBytes","expandedLabels","generatedLabels","elapsedUs","candidateCount"):
            count(alt.get(field),"altSearch."+field)
        landmarks=array(alt.get("landmarks"),"altSearch.landmarks")
        for id in landmarks: text(id,"altSearch.landmark")
        if len(set(landmarks))!=len(landmarks): raise ValueError("ALT 기준점 중복")
        if "dataModel" not in data or len(landmarks)>data["dataModel"]["graphNodes"] or alt["distanceTableBytes"]!=len(landmarks)*data["dataModel"]["graphNodes"]*2*8:
            raise ValueError("ALT 거리 표 크기와 기준점·노드 수가 일치하지 않습니다.")
        if len(additional)>1 or alt["candidateCount"]!=len(additional) or alt["expandedLabels"]>alt["generatedLabels"]:
            raise ValueError("ALT 경로·탐색 통계가 올바르지 않습니다.")
        for path in additional:
            if path["algo"]!="alt" or (path.get("visitedCount"),path.get("elapsedUs"))!=(alt["expandedLabels"],alt["elapsedUs"]):
                raise ValueError("ALT 경로와 탐색 정보가 다릅니다.")
    candidates=array(data.get("paretoPaths",[]),"paretoPaths")
    for path in candidates: validate_path(path)
    previous_cost=-1; previous_time=math.inf
    for cost,time in sorted((p["totalCost"],p["totalTime"]) for p in candidates):
        if cost<=previous_cost or time>=previous_time:
            raise ValueError("Pareto 후보에 중복 또는 지배되는 경로가 있습니다.")
        previous_cost=cost; previous_time=time
    if strict or "paretoSearch" in data:
        search=record(data.get("paretoSearch"),"paretoSearch")
        if type(search.get("complete")) is not bool: raise ValueError("paretoSearch.complete: 참·거짓 필요")
        for field in ("labelLimit","expandedLabels","generatedLabels","elapsedUs","candidateCount"):
            count(search.get(field),"paretoSearch."+field)
        if search["candidateCount"]!=len(candidates): raise ValueError("Pareto 후보 수가 결과와 다릅니다.")
        if search.get("objectives") != ["cost","time"]: raise ValueError("Pareto 평가 기준이 올바르지 않습니다.")
        if not search["expandedLabels"]<=search["generatedLabels"]<=search["labelLimit"]:
            raise ValueError("Pareto 생성·확장 라벨 통계가 일치하지 않습니다.")
        if "altSearch" in data and search["complete"]:
            expected=min(((p["totalTime"],p["totalCost"]) for p in candidates),default=None)
            actual=(additional[0]["totalTime"],additional[0]["totalCost"]) if additional else None
            if actual!=expected: raise ValueError("ALT 최단시간과 완전 Pareto 결과가 다릅니다.")
    if "budgetAnalysis" in data:
        analysis=record(data["budgetAnalysis"],"budgetAnalysis")
        if analysis.get("version")!="budget-fit-v1":
            raise ValueError("budgetAnalysis.version: 지원하지 않는 버전")
        requested=count(analysis.get("requestedBudget"),"budgetAnalysis.requestedBudget")
        if requested!=budget: raise ValueError("budgetAnalysis: 요청 예산 불일치")
        if type(analysis.get("affordable")) is not bool:
            raise ValueError("budgetAnalysis.affordable: 참·거짓 필요")
        minimum=analysis.get("minimumRequiredCost")
        if minimum is not None: minimum=count(minimum,"budgetAnalysis.minimumRequiredCost")
        shortfall=count(analysis.get("shortfall"),"budgetAnalysis.shortfall")
        fastest=analysis.get("fastestAffordableCost")
        if fastest is not None: fastest=count(fastest,"budgetAnalysis.fastestAffordableCost")
        remaining=analysis.get("remainingAfterFastest")
        if remaining is not None: remaining=count(remaining,"budgetAnalysis.remainingAfterFastest")
        affordable=bool(paths)
        if analysis["affordable"]!=affordable:
            raise ValueError("budgetAnalysis: 경로 존재 여부와 예산 판정 불일치")
        if shortfall!=(max(0,minimum-budget) if minimum is not None else 0):
            raise ValueError("budgetAnalysis.shortfall: 최소 비용과 불일치")
        expected_constraint="none" if affordable else "budget" if minimum is not None else "walk-or-connectivity"
        if analysis.get("limitingConstraint")!=expected_constraint:
            raise ValueError("budgetAnalysis.limitingConstraint: 판정 불일치")
        if affordable:
            expected_min=min(path["totalCost"] for path in paths)
            expected_fast=min(paths,key=lambda path:(path["totalTime"],path["totalCost"]))["totalCost"]
            if minimum!=expected_min or fastest!=expected_fast or remaining!=budget-fastest:
                raise ValueError("budgetAnalysis: 추천 경로 비용 집계 불일치")
        elif fastest is not None or remaining is not None or (minimum is not None and minimum<=budget):
            raise ValueError("budgetAnalysis: 불가능 경로의 예산 정보 오류")
    return data
