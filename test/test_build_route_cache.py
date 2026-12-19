import json
from pathlib import Path
import sys
import tempfile
import unittest
from unittest import mock

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT / "scripts"))
import build_route_cache


class Response:
    def raise_for_status(self): pass
    def json(self):
        return {"code":"Ok","routes":[{
            "distance":1234.5,"duration":456.7,
            "geometry":{"type":"LineString","coordinates":[[127.0,37.0],[127.01,37.01]]},
        }]}


class RouteCacheTest(unittest.TestCase):
    def files(self, directory):
        bus=Path(directory)/"bus.json"
        req=Path(directory)/"requests.json"
        out=Path(directory)/"cache.json"
        bus.write_text(json.dumps({"routes":[{"stops":[
            {"id":"a","name":"A","lat":37.0,"lng":127.0},
            {"id":"b","name":"B","lat":37.01,"lng":127.01},
        ]}],"fare":2150}),encoding="utf-8")
        req.write_text(json.dumps({"schemaVersion":1,"requests":[
            {"from":"a","to":"b","mode":"taxi"}
        ]}),encoding="utf-8")
        return bus,req,out

    def test_builds_valid_atomic_cache(self):
        with tempfile.TemporaryDirectory() as directory:
            bus,req,out=self.files(directory)
            session=mock.Mock(); session.get.return_value=Response()
            payload=build_route_cache.build_cache(req,bus,out,session)
            saved=json.loads(out.read_text(encoding="utf-8"))
        self.assertEqual(payload["edges"][0]["distanceMeters"],1234.5)
        self.assertEqual(saved["edges"][0]["geometry"][1],[127.01,37.01])
        self.assertIn("route/v1/driving",session.get.call_args.args[0])

    def test_failure_preserves_previous_cache(self):
        with tempfile.TemporaryDirectory() as directory:
            bus,req,out=self.files(directory)
            out.write_text("previous",encoding="utf-8")
            session=mock.Mock(); session.get.side_effect=build_route_cache.requests.Timeout()
            with self.assertRaises(RuntimeError):
                build_route_cache.build_cache(req,bus,out,session)
            self.assertEqual(out.read_text(encoding="utf-8"),"previous")

    def test_walk_uses_configured_profile_endpoint(self):
        with tempfile.TemporaryDirectory() as directory, \
                mock.patch.dict(build_route_cache.os.environ,{"NIGHTWAY_OSRM_FOOT_URL":"https://foot.example"}):
            bus,req,out=self.files(directory)
            req.write_text(json.dumps({"schemaVersion":1,"requests":[
                {"from":"a","to":"b","mode":"walk"}
            ]}),encoding="utf-8")
            session=mock.Mock(); session.get.return_value=Response()
            build_route_cache.build_cache(req,bus,out,session)
            self.assertIn("https://foot.example/route/v1/foot",session.get.call_args.args[0])

    def test_loads_manual_and_bike_nodes_and_throttles(self):
        with tempfile.TemporaryDirectory() as directory:
            bus,req,out=self.files(directory)
            bikes=Path(directory)/"bikes.json"
            bikes.write_text(json.dumps({"stations":[
                {"id":"station","lat":37.02,"lng":127.02}
            ]}),encoding="utf-8")
            req.write_text(json.dumps({"schemaVersion":1,"requests":[
                {"from":"a","to":"station","mode":"walk"},
                {"from":"station","to":"nbus_stop","mode":"bike"},
            ]}),encoding="utf-8")
            session=mock.Mock(); session.get.return_value=Response()
            with mock.patch.object(build_route_cache.time,"sleep") as sleep:
                payload=build_route_cache.build_cache(
                    req,bus,out,session,bikes_path=bikes,request_interval=1.05)
            self.assertEqual(len(payload["edges"]),2)
            sleep.assert_called_once_with(1.05)

    def test_rejects_duplicate_and_bad_geometry(self):
        with tempfile.TemporaryDirectory() as directory:
            bus,req,out=self.files(directory)
            data=json.loads(req.read_text(encoding="utf-8")); data["requests"]*=2
            req.write_text(json.dumps(data),encoding="utf-8")
            with self.assertRaisesRegex(ValueError,"중복"):
                build_route_cache.build_cache(req,bus,out,mock.Mock())


if __name__=="__main__": unittest.main()
