import copy
import json
import os
from pathlib import Path
import sys
import tempfile
import unittest
from unittest import mock

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT/"scripts"))
from data_validation import validate_bus, validate_bikes
import web_app


class DataValidationTest(unittest.TestCase):
    def setUp(self):
        self.stop={"id":"N13_07","name":"Stop","lat":37.0,"lng":127.0}
        self.bus={"fare":2150,"routes":[{"id":"N","stops":[self.stop]}]}
        self.station={"id":"b","name":"Bike","lat":37.0,"lng":127.001,"available":1,"racks":0}
        self.bikes={"stations":[self.station]}

    def test_bus_scalar_types(self):
        for value in (-1,True,2150.0,2150.9,"2150",4294967296,None):
            with self.subTest(fare=value),self.assertRaises(ValueError):
                validate_bus({**self.bus,"fare":value})

    def test_container_types(self):
        for data in (None,[],{"fare":0,"routes":{}},{"fare":0,"routes":[{}]},
                     {"fare":0,"routes":[{"id":"N","stops":{}}]}):
            with self.subTest(bus=data),self.assertRaises(ValueError):
                validate_bus(data)
        for data in (None,[],{"stations":{}},{"stations":[None]}):
            with self.subTest(bikes=data),self.assertRaises(ValueError):
                validate_bikes(data)

    def test_location_identity_and_coordinate_types(self):
        for field,value in (("id",""),("id","\t"),("name",None),("name"," "),
                            ("lat",True),("lat","37"),("lat",float("nan")),("lat",91),
                            ("lng",float("inf")),("lng",-181)):
            with self.subTest(field=field,value=value):
                bus=copy.deepcopy(self.bus); bus["routes"][0]["stops"][0][field]=value
                bikes=copy.deepcopy(self.bikes); bikes["stations"][0][field]=value
                with self.assertRaises(ValueError): validate_bus(bus)
                with self.assertRaises(ValueError): validate_bikes(bikes)

    def test_duplicate_routes_and_conflicting_shared_stop(self):
        bus=copy.deepcopy(self.bus); bus["routes"].append(copy.deepcopy(bus["routes"][0]))
        with self.assertRaises(ValueError): validate_bus(bus)
        bus["routes"][1]["id"]="M"
        validate_bus(bus)
        for field,value in (("name","Other"),("lat",38),("lng",128)):
            bad=copy.deepcopy(bus); bad["routes"][1]["stops"][0][field]=value
            with self.subTest(field=field),self.assertRaises(ValueError): validate_bus(bad)

    def test_all_stations_validate_not_only_nearby(self):
        for field,value in (("available",1.5),("available",True),("available",-1),
                            ("available",4294967296),("racks",-1),("returnAvailable",0),
                            ("returnAvailable","true")):
            bikes=copy.deepcopy(self.bikes)
            bikes["stations"][0].update({"lat":38,field:value})
            with self.subTest(field=field,value=value),self.assertRaises(ValueError): validate_bikes(bikes)

    def test_station_duplicates_and_node_conflicts(self):
        bikes=copy.deepcopy(self.bikes); bikes["stations"].append({**self.station,"lat":38})
        with self.assertRaises(ValueError): validate_bikes(bikes)
        with self.assertRaises(ValueError): validate_bikes(self.bikes,{"b"})

    def test_metadata_types_and_counts(self):
        for key,value in (("source",123),("source",""),("fetchedAt",""),("total",2),("total",1.0)):
            with self.subTest(key=key,value=value),self.assertRaises(ValueError):
                validate_bikes({**self.bikes,key:value})
        validate_bikes({**self.bikes,"source":None,"fetchedAt":None,"total":1})

    def test_inventory_not_rack_capacity_and_unknown_return(self):
        for status in (True,False,None):
            data={"stations":[{**self.station,"available":100,"racks":0,"returnAvailable":status}]}
            self.assertIs(validate_bikes(data),data)

    def test_web_fails_closed_on_invalid_or_missing_snapshot(self):
        with tempfile.TemporaryDirectory() as directory:
            path=Path(directory)
            (path/"nightbus.json").write_text(json.dumps(self.bus),encoding="utf-8")
            with mock.patch.object(web_app,"DATA_DIR",path),mock.patch.object(web_app,"run_nightway") as run:
                client=web_app.app.test_client()
                self.assertEqual(client.get("/api/nodes").status_code,500)
                bad=copy.deepcopy(self.bikes); bad["stations"][0].update(lat=95)
                (path/"bike_stations.json").write_text(json.dumps(bad),encoding="utf-8")
                self.assertEqual(client.get("/api/nodes").status_code,500)
                response=client.post("/api/route",json={"start":"N13_07","end":"nbus_stop"})
                self.assertEqual(response.status_code,500)
                self.assertTrue(response.is_json)
                run.assert_not_called()

    def test_current_saved_data_and_node_counts(self):
        validate_bus(json.loads((ROOT/"data/nightbus_official.json").read_text(encoding="utf-8")))
        validate_bikes(json.loads((ROOT/"data/bike_stations.json").read_text(encoding="utf-8")))
        nodes=web_app.load_nodes()
        self.assertEqual(len(nodes),1483)
        self.assertEqual(sum(node["type"]=="따릉이" for node in nodes),0)
        self.assertEqual(len({node["id"] for node in nodes}),1483)
        self.assertFalse(any("(가상)" in node["name"] for node in nodes))

    def test_official_nodes_include_served_route_names(self):
        nodes = web_app.load_nodes()
        self.assertEqual(len(nodes), 1483)
        self.assertTrue(any("N13" in node["routes"] for node in nodes))
        self.assertTrue(all(node["routes"] and node["type"] == "심야버스" for node in nodes))


if __name__ == "__main__": unittest.main()
