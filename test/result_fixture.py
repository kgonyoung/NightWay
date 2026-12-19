"""Minimal, self-contained schema 2 examples for result and API validation."""
def step(a="s",b="g",mode="도보",cost=0,time=20,action="",route="",boarding=False):
    points={"s":(37.,127.),"m":(37.005,127.005),"g":(37.01,127.01)}
    return {"from":a,"to":b,"fromName":a,"toName":b,"fromLat":points[a][0],"fromLng":points[a][1],
            "toLat":points[b][0],"toLng":points[b][1],"mode":mode,"cost":cost,"time":time,
            "distance":0 if a==b else 1.,"bikeAction":action,"routeId":route,"busBoarding":boarding}


def path(steps,label="test",algo="dijkstra"):
    return {"label":label,"algo":algo,"steps":steps,"totalCost":sum(s["cost"] for s in steps),
            "totalTime":sum(s["time"] for s in steps),"totalDistance":sum(s["distance"] for s in steps),
            "totalWalkTime":sum(s["time"] for s in steps if s["mode"]=="도보"),
            "busBoardings":sum(s["busBoarding"] for s in steps),
            "bikeRentals":sum(s["bikeAction"]=="대여" for s in steps),"visitedCount":10,"elapsedUs":20}


def results():
    walk=path([step()])
    bike=path([step("s","s","따릉이",1000,1,"대여"),step("s","g","따릉이",0,5,"이동"),
               step("g","g","따릉이",0,1,"반납")],label="bike",algo="pareto")
    return {"schemaVersion":2,"query":{"start":"s","end":"g","startName":"s","endName":"g",
            "startLat":37.,"startLng":127.,"endLat":37.01,"endLng":127.01,"budget":5000,"maxWalkTime":30},
            "paths":[walk],"paretoPaths":[{**walk,"algo":"pareto"},bike],
            "fareModel":{"version":"bus-boarding-v1","busCharging":"per_boarding","transferDiscount":False},
            "bikeModel":{"version":"station-rental-v1","rentalFare":1000,"handlingMinutesPerAction":1,"maxRideMinutes":60},
            "dataModel":{"prototype":True,"bikeSource":"test","bikeFetchedAt":None,"bikeStations":2,
                         "unknownReturnStations":2,"graphNodes":3,"graphEdges":8,
                         "estimatedTravelTimes":True,"busWaitingTimeIncluded":False,"syntheticServices":[]},
            "paretoSearch":{"complete":True,"labelLimit":100000,"expandedLabels":20,
                             "generatedLabels":30,"elapsedUs":20,"candidateCount":2,"objectives":["cost","time"]}}
