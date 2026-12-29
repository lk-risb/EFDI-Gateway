"""What may leave the gateway is decided once (protocols/vendors/random/output_gate.py). Every output is driven here with real samples
through its own handler, and each rule is checked on all of them: a new output is one more entry in OUTPUTS."""

import json
import pathlib
import sys
import time
from types import SimpleNamespace

import pytest

ROOT = pathlib.Path(__file__).resolve().parents[1]
for sub in ("compose/control", "compose"):
    sys.path.insert(0, str(ROOT / sub))

from bridges.vendors.random import relay_out  # noqa: E402
from bridges.vendors.sitaware import sitaware_bridge  # noqa: E402
from bridges.vendors.tak import tak_bridge  # noqa: E402
from layers.vendors.sitaware import nffi_layer, sitaware_layer  # noqa: E402
from layers.vendors.tak import tak_alert_layer  # noqa: E402
from protocols.vendors.random import output_gate, release_rules, track_hook  # noqa: E402
from protocols.vendors.random.output_gate import OutputGate  # noqa: E402

KEY = "XX/ORG/gateway1/land/radar-a/friendly/unit/x/{}/tracks/v1"


def _uids(xml: str) -> bool:
    return "t-x-d-d" in xml[:400]


class Tak:
    """Everything the bridge sends; `on_map` replays the sends as a TAK client would."""
    name, hook, merges = "tak", "TAK", True

    def __init__(self, monkeypatch):
        self.sent, self.gate = [], OutputGate("tak", "TAK")
        monkeypatch.setattr(tak_bridge, "_gate", self.gate)
        self.sender = SimpleNamespace(send=self.sent.append, drop_tak_ingress=True, echo_guard=None)
        self.handle = tak_bridge.make_handler("a-f-G", self.sender, False)

    def on_map(self) -> bool:
        return bool(self.sent) and not _uids(self.sent[-1])

    def text(self) -> str:
        return "".join(self.sent)


class Partner(Tak):
    name, hook, merges = "partner", "PARTNER", False

    def __init__(self, monkeypatch):
        self.sent, self.gate = [], OutputGate("partner", "PARTNER", merged=False)
        self.handle = relay_out.out_handler("a-f-G", 60, lambda xml, *_: self.sent.append(xml), self.gate)


class SitaWare:
    name, hook, merges = "sitaware", "SITAWARE", True

    def __init__(self, monkeypatch):
        self.gate = OutputGate("sitaware", "SITAWARE", max_bytes=sitaware_layer.MAX_ZENOH_PAYLOAD)
        monkeypatch.setattr(sitaware_bridge, "_gate", self.gate)
        self.cache = sitaware_layer.NVGFeedCache(60, 100)
        self.handle = sitaware_bridge.make_handler("SFGPU----------", self.cache, False)

    def on_map(self) -> bool:
        return self.cache.document()[1] == 1

    def text(self) -> str:
        return self.cache.document()[0].decode()


class Nffi:
    name, hook, merges = "sitaware", "SITAWARE", None          # force tracks: no twin is ever held back here

    def __init__(self, monkeypatch):
        self.feed = nffi_layer.NffiFeed()
        self.gate, self.handle = self.feed.policy, nffi_layer.sample_handler(self.feed)

    def on_map(self) -> bool:
        return len(self.feed.messages()) == 1

    def text(self) -> str:
        return b"".join(self.feed.messages()).decode("utf-8", "replace")


OUTPUTS = [Tak, SitaWare, Nffi, Partner]


@pytest.fixture(params=OUTPUTS, ids=lambda c: c.__name__.lower())
def output(request, monkeypatch):
    for name in ("TAK_OUT_HOOK", "SITAWARE_OUT_HOOK", "PARTNER_OUT_HOOK", "C2_OUT_HOOK"):
        monkeypatch.delenv(name, raising=False)
    return request.param(monkeypatch)


@pytest.fixture
def rules(monkeypatch):
    held = []
    monkeypatch.setattr(release_rules, "_rules", lambda: held)
    return held


def track(**more) -> dict:
    return {"uid": "u-1", "_src": "feed-a", "callsign": "ALFA", "lat_deg": 54.7, "lon_deg": 25.3, "tak_team": "Cyan", "tak_role": "Team Member",
            "affiliation": "friendly", "_ts": time.time(), **more}


def sample(body, key=KEY):
    return SimpleNamespace(key_expr=key.format("u-1"), payload=body if isinstance(body, bytes) else json.dumps(body).encode(), timestamp=None)


def test_a_track_without_a_rule_reaches_every_output(output, rules):
    output.handle(sample(track()))
    assert output.on_map() and "ALFA" in output.text()


def test_a_held_back_source_reaches_no_output(output, rules):
    rules.append(("feed-a", "", set()))
    output.handle(sample(track()))
    assert not output.on_map() and "ALFA" not in output.text()


def test_a_rule_made_later_takes_the_marker_away_at_the_next_report(output, rules):
    output.handle(sample(track()))
    rules.append(("feed-a", "", set()))
    output.handle(sample(track()))
    assert not output.on_map()


def test_a_shown_object_can_always_be_deleted(output, rules):
    output.handle(sample(track()))
    rules.append(("feed-a", "", set()))
    output.handle(sample({"uid": "u-1", "_src": "feed-a", "_delete": True}))
    assert not output.on_map()


def test_a_delete_of_a_held_back_object_names_nothing(output, rules):
    rules.append(("feed-a", "", set()))
    output.handle(sample({"uid": "u-1", "_src": "feed-a", "_delete": True}))
    assert "u-1" not in output.text().lower()


def test_the_hook_changes_or_keeps_off_on_every_output(output, rules, monkeypatch):
    seen = []
    monkeypatch.setattr(track_hook, "_load", lambda c2: lambda t: seen.append(c2) or (None if t["callsign"] == "SECRET" else dict(t, callsign="BRAVO")))
    output.handle(sample(track()))
    assert "BRAVO" in output.text() and "ALFA" not in output.text() and seen[-1] == output.hook
    output.handle(sample(track(callsign="SECRET")))
    assert not output.on_map() and "SECRET" not in output.text()


def test_views_other_than_json_and_broken_samples_are_not_drawn(output, rules):
    for body in (b"{", b"[1]", b"\xff", b'"x"'):
        output.handle(sample(body))
    if output.name != "tak" and not isinstance(output, SitaWare):                 # those two decode SAPIENT (sapient_fallback)
        output.handle(sample(track(), KEY.replace("/tracks/v1", "/sapient/tracks/v1")))
    output.handle(sample(track(), KEY.replace("/tracks/v1", "/raw/tracks/v1")))
    assert not output.on_map()


def test_a_raw_radar_track_waits_for_fusion_on_every_output(output, rules):
    output.handle(sample(track(_src="ASTERIX CAT-48 Ed.1.32")))
    assert not output.on_map()
    output.handle(sample(track(_src="ASTERIX CAT-48 Ed.1.32"), "XX/ORG/gateway1/air/trackfusion/fused/friendly/aircraft/{}/tracks/v1"))
    assert output.on_map()


def test_a_duplicate_is_taken_away_and_the_kept_copy_moves(output, rules):
    output.handle(sample(track()))
    output.gate.twins.hold("u-1", {})
    output.handle(sample(track()))
    assert output.on_map() is (output.merges is None), "a force track is never hidden as a duplicate"


def test_the_civil_copy_of_a_military_aircraft_is_not_drawn(output, rules):
    output.gate.twins.on_military(SimpleNamespace(payload=b'{"icao24": "4ca7b1"}'))
    output.handle(sample(track(icao24="4CA7B1"), "XX/ORG/gateway1/air/feed-a/friendly/civ/aircraft/{}/tracks/v1"))
    assert output.on_map() is (output.merges is None)


def test_only_our_own_c2_learns_of_the_copies_merged_into_a_track(output, rules):
    output.gate.twins.hold("other", {"keeper": "u-1", "source": "radar-b", "fused_dlat": 0.01, "fused_dlon": 0.0, "fused_ce_m": 5.0})
    output.handle(sample(track()))
    assert ("54.71" in output.text()) is bool(output.merges)
    assert ("radar-b" in output.text().lower()) is bool(output.merges), "a merged source may be held back from the partner"


def test_a_hook_that_removes_the_address_does_not_make_an_aircraft_a_duplicate(output, rules, monkeypatch):
    monkeypatch.setattr(track_hook, "_load", lambda c2: lambda t: {k: v for k, v in t.items() if k != "icao24"})
    output.gate.twins.hold("u-1", {})
    output.handle(sample(track(icao24="4ca7b1")))
    assert output.on_map()


def test_a_hook_cannot_undo_the_echo_guard(rules, monkeypatch):
    monkeypatch.setattr(track_hook, "_load", lambda c2: lambda t: {k: v for k, v in t.items() if k != "_ingress"})
    tak, sitaware = Tak(monkeypatch), SitaWare(monkeypatch)
    tak.handle(sample(track(_ingress="tak_server")))
    sitaware.handle(sample(track(_ingress="sitaware_nvg")))
    assert not tak.sent and not sitaware.on_map()


def test_a_large_area_goes_to_tak_and_not_to_sitaware(rules, monkeypatch):
    big = track(note="x" * (sitaware_layer.MAX_ZENOH_PAYLOAD + 1))
    tak, sitaware = Tak(monkeypatch), SitaWare(monkeypatch)
    tak.handle(sample(big))
    sitaware.handle(sample(big))
    assert tak.on_map() and not sitaware.on_map()


# The radar site marker, its beam and the chat alerts are outputs too. Before the gate they asked nobody.

RADAR = {"_src": "ASTERIX CAT-34 Ed.1.29", "sac": 1, "sic": 2, "sensor_id": "1-2", "sensor_name": "RADAR A", "sensor_type": "radar", "msg_type": "north_marker",
         "rotation_s": 4.0, "radar_range_m": 50000, "lat_deg": 54.7, "lon_deg": 25.3}
RADAR_KEY = "XX/ORG/gateway1/land/001-002/radar/friendly/radar/{}/tracks/v1"


def test_a_release_rule_holds_for_the_radar_marker_its_beam_and_its_keepalive(rules, monkeypatch):
    tak = Tak(monkeypatch)
    monkeypatch.setattr(tak_bridge, "_radar_markers", tak_bridge.radar_marker.RadarMarkers())
    handle = tak_bridge.make_radar_status_handler(tak.sender, False, ticker=False)
    handle(sample(dict(RADAR, _ts=time.time()), RADAR_KEY))
    assert tak.on_map() and tak_bridge.radar_events(set())
    rules.append(("ASTERIX CAT-34", "", set()))
    assert tak_bridge.radar_events(set()) == [], "the beam and the keepalive are sent from memory"
    handle(sample(dict(RADAR, _ts=time.time()), RADAR_KEY))
    assert not tak.on_map()


def test_a_held_back_sensor_raises_no_chat_alert(rules, monkeypatch):
    sent = []
    monkeypatch.setattr(tak_alert_layer, "_alerted", set())
    sensor = {"uid": "s-1", "_src": "feed-a", "sensor_type": "acoustic", "sensor_name": "MIC A", "last_detection_ts": time.time(), "lat_deg": 54.7, "lon_deg": 25.3}
    region = {"_src": "feed-a", "alert_type": "region_alert", "alert_id": "1", "country": "LT", "area": "A", "level": "red"}
    event = {"_src": "feed-a", "alert_type": "incident", "title": "T", "url": "U"}
    makers = ((tak_alert_layer.make_acoustic_handler, sensor), (tak_alert_layer.make_region_alert_handler, region), (tak_alert_layer.make_event_handler, event))
    rules.append(("feed-a", "", set()))
    for make, body in makers:
        make(SimpleNamespace(send=sent.append), False)(sample(body))
    assert sent == []
    rules.clear()
    for make, body in makers:
        make(SimpleNamespace(send=sent.append), False)(sample(body))
    assert len(sent) == 3


def test_what_the_gate_remembers_is_bounded(monkeypatch, rules):
    monkeypatch.setattr(output_gate, "MAX_SHOWN", 10)
    gate = OutputGate("tak", "TAK")
    for i in range(50):
        gate.judge(track(uid=str(i)), "k/{}".format(i))
    assert len(gate._shown) <= 10


def test_no_output_reads_a_number_that_is_none():
    import types
    from protocols.vendors.random.output_gate import OutputGate
    gate = OutputGate("tak", "TAK")
    key = "XX/ORG/gateway1/air/x/y/unknown/aircraft/a/tracks/v1"
    read = lambda text: gate.read(types.SimpleNamespace(payload=text.encode(), key_expr=key))  # noqa: E731
    track = read('{"uid": "a", "lat_deg": 54.6, "lon_deg": 25.2, "alt_m": NaN, "speed_ms": 1e999, "stale_s": -Infinity, "heading_deg": 90}')
    assert track["heading_deg"] == 90 and not {"alt_m", "speed_ms", "stale_s"} & set(track)
    assert read('{"uid": "a", "lat_deg": NaN, "lon_deg": 25.2}') is None
    assert read('{"uid": "a", "lat_deg": 154.6, "lon_deg": 25.2}') is None
    assert read('{"uid": "a", "lat_deg": 0, "lon_deg": 0, "_delete": true}')["_delete"] is True, "a delete always passes"


def test_a_direction_finder_is_not_taken_for_the_mlat_that_fusion_redraws():
    """"ASTERIX CAT-20" is also how "ASTERIX CAT-205" begins: its positions reached no map."""
    held = [n for n in (20, 48, 205, 21, 62) if output_gate.waits_for_fusion({"_src": "ASTERIX CAT-{} Ed.1.0".format(n)}, "air/r/x")]
    assert held == [20, 48] and not output_gate.waits_for_fusion({"_src": "ASTERIX CAT-48 Ed.1.0"}, "air/trackfusion/fused/x")


def test_an_object_that_was_deleted_is_not_deleted_again_by_a_later_rule(rules):
    gate = OutputGate("tak", "TAK")
    key = "XX/ORG/gateway1/air/x/y/unknown/aircraft/a/tracks/v1"
    assert gate.judge({"uid": "a", "_src": "x", "lat_deg": 54.0, "lon_deg": 25.0}, key)[0] == output_gate.SHOW
    assert gate.judge({"uid": "a", "_src": "x", "_delete": True}, key)[0] == output_gate.REMOVE
    gate.allowed = lambda track: False
    assert gate.judge({"uid": "a", "_src": "x", "lat_deg": 54.0, "lon_deg": 25.0}, key)[0] == output_gate.HOLD
