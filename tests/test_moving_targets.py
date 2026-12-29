"""A sensor reports the same object again and again: every report must come through. What a decoder publishes comes back to its own echo filter
(the filter listens to this pod's tracks), and must not make the object's next report an echo of itself."""
import json
import types

import pytest

from protocols.vendors.random import fusion_checks
from translator import engine

ROOT = "xx/org/unit/gateway9"


class Loop:
    """One route with the gateway's real checks; what it publishes is handed to the subscriptions those checks opened, as Zenoh does."""

    def __init__(self, name: str):
        self.route = engine.load_routes()[name]
        self.listeners = []
        self.stages, _ = fusion_checks.make_stages(self.route["stages"], ROOT, None, lambda session, key, callback: self.listeners.append(callback))

    def send(self, topic: str, data: bytes) -> list:
        out = engine.process(self.route, topic, data, ROOT, self.stages)
        for key, record in out:
            for listener in self.listeners:
                listener(types.SimpleNamespace(key_expr=key + "/tracks/v1", payload=json.dumps(record).encode()))
        return [record for _, record in out]


def cot(lat: float, uid: str = "drone-7", callsign: str = "Drone seven") -> bytes:
    return ('<event version="2.0" uid="{}" type="a-h-A" how="m-r" time="2026-12-22T00:00:00Z" start="2026-12-22T00:00:00Z" stale="2099-12-22T00:10:00Z">'
            '<point lat="{}" lon="24" hae="900" ce="20" le="20"/><detail><contact callsign="{}"/></detail></event>').format(uid, lat, callsign).encode()


@pytest.mark.parametrize("name,topic", [("cot-in", ROOT + "/raw/cot-in/radar-a"), ("cot", ROOT + "/raw/cot/x")])
def test_every_report_of_a_moving_object_comes_through(name, topic):
    loop = Loop(name)
    assert [r["lat_deg"] for lat in (54.1, 54.2, 54.3) for r in loop.send(topic, cot(lat))] == [54.1, 54.2, 54.3]


def test_a_copy_of_our_own_track_is_still_an_echo():
    loop = Loop("cot")
    for listener in loop.listeners:
        listener(types.SimpleNamespace(key_expr=ROOT + "/land/x", payload=json.dumps({"uid": "OWN-SENSOR-12", "sensor_id": "OWN-SENSOR-12", "_src": "ours"}).encode()))
    assert loop.send(ROOT + "/raw/cot/x", cot(54.1, uid="partner-copy", callsign="OWN-SENSOR-12")) == []
    assert loop.send(ROOT + "/raw/cot/x", cot(54.1, uid="partner-copy", callsign="OWN-SENSOR-12")) == []
