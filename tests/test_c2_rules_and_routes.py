"""Who may see what, and that nobody is lost on the way: release rules by side, a rules file that cannot be read, TAK users in the air and at sea,
military aircraft, and what the outputs keep in memory."""

import json
import pathlib
import sys
import time
from types import SimpleNamespace

import pytest

ROOT = pathlib.Path(__file__).resolve().parents[1]
for sub in ("compose/control", "compose"):
    sys.path.insert(0, str(ROOT / sub))

from bridges.vendors.tak import tak_bridge  # noqa: E402
from layers.vendors.sitaware import ffi_layer, nffi_layer  # noqa: E402
from protocols.vendors.random import release_rules  # noqa: E402
from protocols.vendors.random.output_gate import HOLD, SHOW, OutputGate  # noqa: E402

R = "XX/ORG/gateway1"


def sample(key, body):
    return SimpleNamespace(key_expr=key, payload=json.dumps(body).encode(), timestamp=None)


@pytest.fixture
def rules_file(tmp_path, monkeypatch):
    monkeypatch.setenv("POD_STATE_DIR", str(tmp_path))
    monkeypatch.setattr(release_rules, "_CACHE_S", 0.0)
    monkeypatch.setattr(release_rules, "_cache", (0.0, 0.0, []))
    path = tmp_path / "integrations" / "release" / "rules.json"
    path.parent.mkdir(parents=True)
    return path


def test_a_rule_for_one_side_holds_for_a_feed_that_states_the_side_in_its_key(rules_file):
    rules_file.write_text(json.dumps({"rules": [{"source": "deepstate", "affiliation": "hostile", "to": []}]}))
    gate, shown = OutputGate("sitaware", "SITAWARE"), []
    handle = gate.handler(lambda track, key: shown.append(track["uid"]), lambda track: None)
    for side in ("hostile", "friendly"):
        handle(sample(f"{R}/land/deepstate/osint/{side}/unit/x/{side}/tracks/v1", {"uid": side, "_src": "deepstatemap.live"}))
    assert shown == ["friendly"]


def test_data_cannot_state_the_side_of_its_key(rules_file):
    rules_file.write_text(json.dumps({"rules": [{"source": "x", "affiliation": "hostile", "to": []}]}))
    gate, shown = OutputGate("tak", "TAK"), []
    gate.handler(lambda track, key: shown.append(track), lambda track: None)(
        sample(f"{R}/land/x/y/hostile/unit/z/1/tracks/v1", {"uid": "1", "_src": "x", "affiliation": "friendly", "_side": "friendly"}))
    assert shown == []


def test_a_rules_file_that_breaks_keeps_the_last_good_rules(rules_file):
    rules_file.write_text(json.dumps({"rules": [{"source": "secret", "to": ["tak"]}]}))
    assert not release_rules.allowed({"_src": "secret"}, "partner")
    rules_file.write_text('{"rules": [{"sou')
    assert not release_rules.allowed({"_src": "secret"}, "partner") and release_rules.allowed({"_src": "other"}, "partner")


def test_rules_nobody_could_ever_read_release_nothing_and_say_so(rules_file, capsys):
    rules_file.write_text("not json")
    assert not release_rules.allowed({"_src": "x"}, "tak") and "rules.json" in capsys.readouterr().out
    rules_file.unlink()
    assert release_rules.allowed({"_src": "x"}, "tak"), "no file is no rule"


USER = {"uid": "ANDROID-1", "_src": "tak", "_ingress": "tak_server", "callsign": "PILOT", "lat_deg": 54.7, "lon_deg": 25.3, "tak_team": "Cyan", "tak_role": "Team Member"}


@pytest.mark.parametrize("domain,cot_type,symbol,numeric", [("land", "a-f-G-U-C", "SFGPUCI---A---", "10032700"), ("air", "a-f-A-C-F", "SFAP", "10030100"), ("sea", "a-f-S-X", "SFSP", "10033000")])
@pytest.mark.parametrize("layer", [nffi_layer, ffi_layer], ids=["nffi", "ffi"])
def test_a_friendly_tak_user_reaches_sitaware_wherever_he_is(layer, domain, cot_type, symbol, numeric, monkeypatch, rules_file):
    from zenoh import KeyExpr
    user, key = dict(USER, cot_type=cot_type), f"{R}/{domain}/tak/eud/friendly/unit/x/ANDROID-1/tracks/v1"
    assert any(KeyExpr(topic.replace(nffi_layer.TOPIC_ROOT, R, 1)).intersects(KeyExpr(key)) for topic in nffi_layer.TOPICS)
    feed = nffi_layer.NffiFeed(layer.track_message)
    nffi_layer.sample_handler(feed)(sample(key, user))
    text = b"".join(feed.messages()).decode("utf-8", "replace")
    assert symbol[:4] in text
    monkeypatch.setattr(ffi_layer, "SYMBOL_STANDARD", "APP-6(D)")
    assert numeric in ffi_layer.track_message(user).decode("utf-8", "replace")


def test_a_military_aircraft_does_not_turn_civil_through_a_copy_that_says_nothing(rules_file):
    gate = OutputGate("tak", "TAK")
    gate.twins.on_military(SimpleNamespace(payload=b'{"icao24": "4ca7b1"}'))
    track = {"uid": "a", "icao24": "4CA7B1", "_src": "feed"}
    assert gate.judge(dict(track), f"{R}/air/feed/adsb/unknown/aircraft/a/tracks/v1")[0] == HOLD
    assert gate.judge(dict(track), f"{R}/air/feed/adsb/mil/aircraft/a/tracks/v1")[0] == SHOW
    assert gate.judge(dict(track, icao24="4ca7b2"), f"{R}/air/feed/adsb/unknown/aircraft/a/tracks/v1")[0] == SHOW


def test_dead_reckoning_forgets_what_ran_out_and_survives_a_bad_entry(monkeypatch):
    sent, now = [], time.time()
    good = {"track": {"uid": "g", "lat_deg": 54.7, "lon_deg": 25.3, "speed_ms": 200.0, "heading_deg": 90.0}, "cot_type": "a-u-A", "stale_s": 120.0, "base_ts": now - 10,
            "base_lat": 54.7, "base_lon": 25.3}
    store = {"old": dict(good, base_ts=now - 500), "bad": dict(good, base_lat="x"), "good": good}
    monkeypatch.setattr(tak_bridge, "_dr_store", store)
    tak_bridge.dead_reckon(SimpleNamespace(send=sent.append), now)
    assert "old" not in store and "good" in store and len(sent) == 1


def test_dead_reckoning_stops_when_a_new_rule_holds_the_source_back(monkeypatch, rules_file):
    sent, now = [], time.time()
    monkeypatch.setattr(tak_bridge, "_gate", OutputGate("tak", "TAK"))
    monkeypatch.setattr(tak_bridge, "_dr_store", {"g": {"track": {"uid": "g", "_src": "x", "lat_deg": 54.7, "lon_deg": 25.3, "speed_ms": 200.0, "heading_deg": 90.0},
                                                        "cot_type": "a-u-A", "stale_s": 120.0, "base_ts": now - 10, "base_lat": 54.7, "base_lon": 25.3}})
    monkeypatch.setattr(tak_bridge._gate, "allowed", lambda track: track["_src"] != "x")
    tak_bridge.dead_reckon(SimpleNamespace(send=sent.append), now)
    assert sent == []


def test_a_radar_delete_from_before_a_restart_names_no_other_marker(monkeypatch, rules_file):
    sent, sender = _tak(monkeypatch)
    monkeypatch.setattr(tak_bridge, "_radar_markers", tak_bridge.radar_marker.RadarMarkers())
    handle = tak_bridge.make_radar_status_handler(sender, False, ticker=False)
    handle(sample(f"{R}/land/001-002/radar/friendly/radar/1-2/tracks/v1", {"uid": "CAT34-1-2", "_delete": True}))
    assert sent and not any("SENS-RADAR" in xml or "BEAM-RADAR" in xml for xml in sent)


def test_one_odd_radar_name_does_not_stop_the_beams_of_the_others(monkeypatch, rules_file):
    sent, sender = _tak(monkeypatch)
    monkeypatch.setattr(tak_bridge, "_radar_markers", tak_bridge.radar_marker.RadarMarkers())
    handle = tak_bridge.make_radar_status_handler(sender, False, ticker=False)
    for sic, name in ((1, 5), (2, "North")):
        handle(sample(f"{R}/land/001-00{sic}/radar/friendly/radar/1-{sic}/tracks/v1",
                      {"uid": f"1-{sic}", "_src": "ASTERIX CAT-34", "sac": 1, "sic": sic, "sensor_id": f"1-{sic}", "sensor_name": name, "sensor_type": "radar",
                       "msg_type": "north_marker", "rotation_s": 4.0, "radar_range_m": 50000, "lat_deg": 54.7, "lon_deg": 25.3, "_ts": time.time()}))
    assert any("NORTH" in xml.upper() for xml in tak_bridge.radar_events(set()))


def test_a_sitaware_import_keeps_the_places_of_the_symbol_and_puts_text_on_the_drawing_key(monkeypatch):
    monkeypatch.syspath_prepend(str(ROOT / "compose" / "bridges" / "vendors" / "sitaware"))
    import sitaware_nvg_bridge as bridge
    from protocols.vendors.random import gateway
    keys = []
    monkeypatch.setattr(gateway, "publish_dual", lambda session, prefix, track, message: keys.append(prefix.split("/")))
    track = {"uid": "u", "callsign": "c", "lat_deg": 1.0, "lon_deg": 2.0}
    for sidc, kind in (("S-GPUCI--------", None), ("S*A*MF---------", None), ("", "nvg_text")):
        bridge.publish(None, {**track, "sidc": sidc, **({"type": kind} if kind else {})}, "sitaware-nvg-x", False)
    assert [(key[-5], *key[-2:]) for key in keys] == [("land", "unknown", "unit"), ("air", "unknown", "aircraft"), ("land", "unknown", "overlay")]


def _tak(monkeypatch):
    sent = []
    monkeypatch.setattr(tak_bridge, "_gate", OutputGate("tak", "TAK"))
    return sent, SimpleNamespace(send=sent.append)


def test_a_call_sign_never_takes_the_side_of_a_track(monkeypatch, rules_file):
    sent, sender = _tak(monkeypatch)
    body = {"uid": "h", "_src": "x", "callsign": "OPS", "lat_deg": 54.7, "lon_deg": 25.3, "_ts": time.time()}
    tak_bridge.make_handler("a-h-A-M-F", sender, False)(sample(f"{R}/air/x/y/hostile/aircraft/z/h/tracks/v1", body))
    assert 'type="a-h-A' in sent[-1]


def test_a_radar_named_only_by_its_uid_in_the_delete_is_forgotten(monkeypatch, rules_file):
    sent, sender = _tak(monkeypatch)
    monkeypatch.setattr(tak_bridge, "_radar_markers", tak_bridge.radar_marker.RadarMarkers())
    handle, key = tak_bridge.make_radar_status_handler(sender, False, ticker=False), f"{R}/land/001-002/radar/friendly/radar/1-2/tracks/v1"
    handle(sample(key, {"uid": "1-2", "_src": "ASTERIX CAT-34", "sac": 1, "sic": 2, "sensor_id": "1-2", "sensor_type": "radar", "msg_type": "north_marker", "rotation_s": 4.0,
                        "radar_range_m": 50000, "lat_deg": 54.7, "lon_deg": 25.3, "_ts": time.time()}))
    marker = sent[-1].split('uid="', 1)[1].split('"')[0]
    assert tak_bridge.radar_events(set())
    handle(sample(key, {"uid": "1-2", "_delete": True}))
    assert tak_bridge.radar_events(set()) == []
    assert any("t-x-d-d" in xml and marker in xml for xml in sent), "the marker that was drawn is the one deleted"


def test_a_partner_is_told_what_is_simulated_and_drawings_are_deleted_as_drawings(monkeypatch, rules_file):
    from bridges.vendors.random import relay_out
    events = []
    handle = relay_out.out_handler("a-u-G", 60, lambda xml, synthetic=False: events.append((xml, synthetic)))
    key, base = f"{R}/land/x/y/unknown/overlay/z/o/tracks/v1", {"_src": "x", "lat_deg": 54.7, "lon_deg": 25.3, "_ts": time.time()}
    handle(sample(key, dict(base, uid="o", geometry={"type": "LineString", "coordinates": [[25.3, 54.7], [25.4, 54.8]]}, shape_style="overlay", shape_stroke="#ff0000")))
    handle(sample(key, {"uid": "o", "_src": "x", "_delete": True}))
    assert "u-d-f" in events[0][0] and "t-x-d-d" in events[-1][0] and "u-d-f" in events[-1][0]
    handle(sample(key, dict(base, uid="s", simulated=True)))
    assert events[-1][1] is True and events[0][1] is False


def test_a_partner_loses_the_trail_with_its_marker(monkeypatch):
    """Through the real start: NEPTUN publishes the marker and its trail on keys that two different subscriptions match."""
    import zenoh
    from bridges.vendors.random import relay_out
    events, subscriptions = [], []
    monkeypatch.setattr(relay_out, "EnvelopeSender", lambda *args: type("Sender", (), {"send": staticmethod(lambda xml, synthetic=False: events.append(xml))}))
    relay_out.start_tak_cot(None, {"name": "a", "key": "from/xx/org/a/v1", "site": "s", "min_s": 1, "release": "out-a", "ping": ""},
                            lambda session, key, handler: subscriptions.append((zenoh.KeyExpr(key), handler)))

    def deliver(key, track):
        took = [handler for pattern, handler in subscriptions if pattern.intersects(zenoh.KeyExpr(key))]
        for handler in took:
            handler(sample(key, track))
        return took

    root, base = relay_out.LOCAL_ROOT, {"_src": "x", "lat_deg": 54.7, "lon_deg": 25.3, "_ts": time.time()}
    marker, trail = f"{root}/air/neptun/hostile/uav/shahed/n/tracks/v1", f"{root}/air/neptun/trail/line/trail/n-TRAIL/tracks/v1"
    first = deliver(marker, dict(base, uid="n"))
    second = deliver(trail, dict(base, uid="n-TRAIL", geometry={"type": "LineString", "coordinates": [[25.3, 54.7], [25.4, 54.8]]},
                                 shape_style="overlay", shape_stroke="#ff0000"))
    assert first and second and first != second
    drawn = {xml.split('uid="', 1)[1].split('"', 1)[0] for xml in events}
    assert len(drawn) == 2
    del events[:]
    deliver(marker, {"uid": "n", "_src": "x", "_delete": True})
    assert all("t-x-d-d" in xml for xml in events) and all(any(uid in xml for xml in events) for uid in drawn)
    assert ["u-d-f" in xml for xml in events if "TRAIL" in xml] == [True]


@pytest.mark.parametrize("layer", ["nffi_layer", "ffi_layer"])
@pytest.mark.parametrize("field", ["cot_time_epoch_s", "_ts"])
@pytest.mark.parametrize("bad", [float("nan"), float("inf"), "abc", 1e300, -5])
def test_a_time_that_is_none_becomes_now(layer, field, bad):
    import importlib
    message = importlib.import_module("layers.vendors.sitaware." + layer).track_message
    track = {k: v for k, v in dict(USER, cot_type="a-f-G-U-C").items() if k not in ("cot_time_epoch_s", "_ts")}
    assert message(dict(track, **{field: bad}), now=1_800_000_000.0) == message(track, now=1_800_000_000.0)


@pytest.mark.parametrize("field", ["heading_deg", "speed_ms", "alt_m"])
def test_a_number_that_is_none_stays_out_of_the_force_track(field):
    for bad in (float("nan"), float("inf"), "abc"):
        text = nffi_layer.track_message(dict(USER, cot_type="a-f-G-U-C", **{field: bad})).decode("utf-8", "replace")
        assert "nan" not in text and "inf<" not in text and "abc" not in text
