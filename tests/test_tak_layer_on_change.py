"""tak_layer sends what stands still once, then as a keep-alive (transformer/layers/vendors/tak/on_change.py)."""

import importlib.util
import json
import pathlib
import sys
import types

ROOT = pathlib.Path(__file__).resolve().parents[1]
for sub in ("compose", "compose/control", "compose/generated", "compose/generated/protocols"):
    sys.path.insert(0, str(ROOT / sub))

_spec = importlib.util.spec_from_file_location("tak_bridge_on_change", ROOT / "compose/bridges/vendors/tak/tak_bridge.py")
bridge = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(bridge)

KEY = "hq/land/mainline_dronuradaras/acoustic/neutral/sensor/json/status"


class Sender:
    def __init__(self):
        self.sent, self.connects, self.gate = [], 1, None

    def send(self, xml):
        self.sent.append(xml)
        return True


def test_an_unchanged_sensor_is_sent_once_and_deleted_when_its_source_goes_silent(monkeypatch):
    now = [1_800_000_000.0]
    monkeypatch.setattr("time.time", lambda: now[0])
    monkeypatch.setenv("TAK_KEEPALIVE_S", "300")
    sender = Sender()
    handler = bridge.make_handler(bridge._TOPIC_COT["land/**/neutral/sensor/**"][0], sender, False, stale_s=240)

    def report():
        track = {"_src": "dronuradaras.lt", "_ts": now[0], "sensor_type": "acoustic", "sensor_id": "S1", "lat_deg": 54.7, "lon_deg": 25.3,
                 "stale_s": 60, "last_seen": str(now[0])}
        handler(types.SimpleNamespace(key_expr=KEY, payload=json.dumps(track).encode(), timestamp=None))

    for _ in range(10):
        now[0] += 15
        report()
        bridge.sweep_unchanged(sender, now[0])
    assert len(sender.sent) == 2                # the first report as ever, the second with a long lifetime, then quiet
    sender.connects += 1
    bridge.sweep_unchanged(sender, now[0])
    assert len(sender.sent) == 3
    now[0] += 61
    bridge.sweep_unchanged(sender, now[0])
    assert len(sender.sent) == 4 and 'uid="EFDI-SENS-S1"' in sender.sent[-1] and 'type="u-d-f"' not in sender.sent[-1]
    now[0] += 15
    report()
    assert len(sender.sent) == 5


def test_a_standing_radar_site_is_not_sent_on_every_report_nor_by_its_own_keepalive(monkeypatch):
    now = [1_800_000_000.0]
    monkeypatch.setattr("time.time", lambda: now[0])
    monkeypatch.setattr(bridge._radar_markers, "_clock", lambda: now[0])
    monkeypatch.setattr(bridge._gate, "allowed", lambda track: True)
    monkeypatch.setenv("TAK_KEEPALIVE_S", "300")
    sender = Sender()
    handler = bridge.make_radar_status_handler(sender, False, ticker=False)
    key = "hq/land/007-008/radar/friendly/radar/7-8/tracks/v1"

    def report():
        track = {"_src": "ASTERIX CAT-34", "_ts": now[0], "sensor_type": "radar", "sensor_id": "7-8", "sac": 7, "sic": 8,
                 "msg_type": "north_marker", "radar_clock_s": now[0] % 86400, "lat_deg": 54.7, "lon_deg": 25.3}
        handler(types.SimpleNamespace(key_expr=key, payload=json.dumps(track).encode(), timestamp=None))

    for _ in range(50):
        now[0] += 4
        report()
    assert len(sender.sent) == 2
    for _ in range(100):
        now[0] += 2
        bridge.radar_events(set(), sender)
        bridge.sweep_unchanged(sender, now[0])
    assert len(sender.sent) == 3                # one keep-alive (300 s) fell due in that time
    handler(types.SimpleNamespace(key_expr=key, payload=json.dumps({"_delete": True, "sensor_id": "7-8", "uid": "7-8"}).encode(), timestamp=None))
    deleted = len(sender.sent)
    assert deleted > 2
    now[0] += 3600
    bridge.sweep_unchanged(sender, now[0])
    assert len(sender.sent) == deleted
