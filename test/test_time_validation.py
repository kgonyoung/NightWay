import sys
import json
import tempfile
from pathlib import Path
import unittest
from unittest import mock

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/"scripts"))
from result_validation import validate_results
from time_validation import night_departure_minute,service_clock
from result_fixture import results,path,step


def scheduled_results():
    data=results()
    data["schemaVersion"]=3
    data["query"].update(departureTime="23:50",departureServiceMinute=1430)
    data["dataModel"]["busWaitingTimeIncluded"]=True
    data["timeModel"]={"version":"scheduled-bus-v1","synthetic":True,"source":"test",
        "serviceDayStartHour":18,"calendarDate":None,"fixedRideDurations":True,
        "waitingAllowed":True,"futureServiceDaysIncluded":False,
        "services":[{"routeId":"N","firstDeparture":1440,"lastDeparture":1460,
            "headwayMinutes":10,"stops":[{"id":"s","offsetMinutes":0},
            {"id":"m","offsetMinutes":3},{"id":"g","offsetMinutes":7}]}]}
    steps=[step("s","m","버스",100,13,route="N",boarding=True),
           step("m","g","버스",0,4,route="N")]
    steps[0].update(waitTime=10,travelTime=3,startServiceMinute=1430,
                    departureServiceMinute=1440,arrivalServiceMinute=1443)
    steps[1].update(waitTime=0,travelTime=4,startServiceMinute=1443,
                    departureServiceMinute=1443,arrivalServiceMinute=1447)
    p=path(steps)
    p.update(totalWaitTime=10,arrivalServiceMinute=1447,arrivalTime="+1일 00:07")
    data["paths"]=[p]; data["paretoPaths"]=[]; data["paretoSearch"]["candidateCount"]=0
    return data


class TimeValidationTest(unittest.TestCase):
    def test_clock_boundaries_and_ascii(self):
        self.assertEqual([night_departure_minute(x) for x in ("18:00","23:59","00:00","17:59")],
                         [1080,1439,1440,2519])
        for invalid in (None,True,0,"24:00","29:00","2:00","00:60"," 00:00","００:００","23:50\n"):
            with self.subTest(value=invalid),self.assertRaises(ValueError): night_departure_minute(invalid)
        self.assertEqual(service_clock(2881),"+2일 00:01")

    def test_valid_midnight_and_continuation(self):
        self.assertIsNotNone(validate_results(scheduled_results()))

    def test_model_metadata_rejected(self):
        changes={"synthetic":False,"version":"live","source":"","serviceDayStartHour":True,
                 "calendarDate":"2026-10-08","fixedRideDurations":False,"waitingAllowed":False,
                 "futureServiceDaysIncluded":True,"services":None}
        for key,value in changes.items():
            data=scheduled_results(); data["timeModel"][key]=value
            with self.subTest(key=key),self.assertRaises(ValueError): validate_results(data)

    def test_schedule_mutations_rejected(self):
        for field,value in (("firstDeparture",1461),("lastDeparture",2879),("headwayMinutes",0),
                            ("headwayMinutes",True),("headwayMinutes",1500),("routeId","unknown"),
                            ("stops",[])):
            data=scheduled_results(); data["timeModel"]["services"][0][field]=value
            with self.subTest(field=field,value=value),self.assertRaises(ValueError): validate_results(data)
        for stops in ([{"id":"s","offsetMinutes":1},{"id":"g","offsetMinutes":7}],
                      [{"id":"s","offsetMinutes":0},{"id":"s","offsetMinutes":3}],
                      [{"id":"s","offsetMinutes":0},{"id":"m","offsetMinutes":4},{"id":"g","offsetMinutes":3}]):
            data=scheduled_results(); data["timeModel"]["services"][0]["stops"]=stops
            with self.subTest(stops=stops),self.assertRaises(ValueError): validate_results(data)
        data=scheduled_results(); data["timeModel"]["services"]*=2
        with self.assertRaises(ValueError): validate_results(data)

    def test_step_and_summary_clock_mutations_rejected(self):
        for index,field,value in ((0,"waitTime",9),(0,"waitTime",True),(0,"travelTime",4),
                (0,"startServiceMinute",1431),(0,"departureServiceMinute",1439),
                (0,"arrivalServiceMinute",1444),(1,"waitTime",1),(1,"arrivalServiceMinute",None)):
            data=scheduled_results(); data["paths"][0]["steps"][index][field]=value
            with self.subTest(index=index,field=field),self.assertRaises(ValueError): validate_results(data)
        for field,value in (("totalWaitTime",9),("arrivalServiceMinute",1448),("arrivalTime","00:07")):
            data=scheduled_results(); data["paths"][0][field]=value
            with self.subTest(field=field),self.assertRaises(ValueError): validate_results(data)

    def test_not_next_trip_or_after_last_trip_rejected(self):
        for departure in (1431,1461):
            data=scheduled_results()
            delta=departure-1430
            data["query"].update(departureTime=service_clock(departure).split()[-1],departureServiceMinute=departure)
            for s in data["paths"][0]["steps"]:
                for f in ("startServiceMinute","departureServiceMinute","arrivalServiceMinute"): s[f]+=delta
            p=data["paths"][0]; p["arrivalServiceMinute"]+=delta; p["arrivalTime"]=service_clock(p["arrivalServiceMinute"])
            with self.subTest(departure=departure),self.assertRaises(ValueError): validate_results(data)

    def test_no_bus_wait_and_empty_trip(self):
        data=scheduled_results(); p=path([step(time=20)])
        p["steps"][0].update(waitTime=0,travelTime=20,startServiceMinute=1430,
                             departureServiceMinute=1430,arrivalServiceMinute=1450)
        p.update(totalWaitTime=0,arrivalServiceMinute=1450,arrivalTime="+1일 00:10")
        data["paths"]=[p]; validate_results(data)
        p["steps"][0].update(waitTime=1,travelTime=19,departureServiceMinute=1431)
        p["totalWaitTime"]=1
        with self.assertRaises(ValueError): validate_results(data)
        data=scheduled_results(); data["query"].update(end="s",endName="s",endLat=37.,endLng=127.)
        p=path([]); p.update(totalWaitTime=0,arrivalServiceMinute=1430,arrivalTime="23:50")
        data["paths"]=[p]; validate_results(data)

    def test_schema_or_query_mismatch_rejected(self):
        for mutate in (lambda d:d.update(schemaVersion=2),lambda d:d["query"].update(departureTime="00:00"),
                       lambda d:d["dataModel"].update(busWaitingTimeIncluded=False),
                       lambda d:d["dataModel"].update(prototype=False)):
            data=scheduled_results(); mutate(data)
            with self.assertRaises(ValueError): validate_results(data)

    def test_schematic_and_online_maps_keep_time_disclaimer(self):
        import visualize
        data=scheduled_results()
        for style in ("schematic","online"):
            with self.subTest(style=style),tempfile.TemporaryDirectory() as directory:
                output=Path(directory)/"map.html"
                self.assertTrue(visualize.draw_map(data,output,style=style))
                markup=output.read_text(encoding="utf-8")
                self.assertIn("실제 버스 시간표 아님",markup)
                self.assertIn("이동 3 + 대기 10분",markup)
                self.assertIn("+1일 00:07",markup)


if __name__=="__main__": unittest.main()
