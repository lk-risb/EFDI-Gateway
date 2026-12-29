"""tak_bridge: only atoms (a-...) become tracks, and the connection defaults to the tak_layer one (mTLS 8089)."""

import os
import importlib.util
import pathlib
import sys
import xml.etree.ElementTree as ET

ROOT = pathlib.Path(__file__).resolve().parents[1]
for sub in ("compose", "compose/control", "compose/generated", "compose/generated/protocols"):
    sys.path.insert(0, str(ROOT / sub))

_spec = importlib.util.spec_from_file_location("tak_bridge", ROOT / "compose/bridges/vendors/tak/tak_bridge.py")
bridge = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(bridge)


def _event(cot_type, uid="ANDROID-1"):
    return ET.fromstring(
        '<event version="2.0" uid="{}" type="{}" how="m-g" time="2026-10-13T13:00:00Z" start="2026-10-13T13:00:00Z" '
        'stale="2026-10-13T13:05:00Z"><point lat="54.7" lon="25.3" hae="100" ce="10" le="10"/><detail/></event>'.format(uid, cot_type))


def test_a_client_position_becomes_a_friendly_land_unit_track():
    topic, record = bridge._normalize_event(_event("a-f-G-U-C"))
    assert topic.endswith("/land/tak/cot/friendly/unit") and record["lat_deg"] == 54.7 and record["_ingress"] == "tak_server"


def test_tasking_and_deletion_frames_are_not_tracks():
    for cot_type in ("t-x-d-d", "t-x-takp-v", "u-d-f", "b-t-f"):
        assert bridge._normalize_event(_event(cot_type)) is None, cot_type


def test_the_connection_defaults_to_the_tak_layer_one_and_tak_ingest_overrides_it(monkeypatch):
    for name in ("TAK_INGEST_PORT", "TAK_INGEST_TLS", "TAK_PORT", "TAK_TLS"):
        monkeypatch.delenv(name, raising=False)
    seen = {}
    monkeypatch.setattr(bridge, "run", lambda args: seen.update(port=args.port, tls=args.tls))
    bridge.main(["--direction", "in", "--host", "x"])
    assert seen == {"port": 8089, "tls": True}
    monkeypatch.setenv("TAK_PORT", "9000")
    monkeypatch.setenv("TAK_INGEST_TLS", "0")
    bridge.main(["--direction", "in", "--host", "x"])
    assert seen == {"port": 9000, "tls": False}


def test_a_tak_client_is_the_app6d_dismounted_individual_in_ffi_and_never_in_the_nvg_feed(monkeypatch):
    from layers.vendors.sitaware import sitaware_layer
    from protocols.vendors.random import ground_unit
    xml = ('<event version="2.0" uid="A1" type="{}" how="m-g" time="2026-10-13T13:00:00Z" start="2026-10-13T13:00:00Z" '
           'stale="2026-10-13T13:05:00Z"><point lat="54.7" lon="25.3" hae="1" ce="1" le="1"/>'
           '<detail><takv device="Pixel" platform="ATAK-CIV"/><contact callsign="Alpha"/><__group name="Cyan" role="{}"/></detail></event>')
    topic, record = bridge._normalize_event(ET.fromstring(xml.format("a-f-G-U-C", "HQ")))
    assert record["tak_role"] == "HQ" and record["tak_team"] == "Cyan" and record["callsign"] == "Alpha"
    # the person symbol FFI carries (ffi_layer, FFI_LAYER_SYMBOL_STANDARD=APP-6(D)): set 27, military, individual
    individual = lambda r: ground_unit.tak_individual_sidc(r.get("cot_type"), r.get("tak_role"))
    assert individual(record) == "10032700001100004600"
    assert individual(dict(record, tak_role="Medic")) == "10032700001101024600"
    assert individual(dict(record, tak_role="RTO")) == "10032700001101044600"
    assert individual(dict(record, tak_role="Sniper")) == "10032700001102094600"
    assert individual(dict(record, tak_role="Forward Observer")) == "10032700001102024600"
    assert individual(dict(record, tak_role="Team Lead")) == "10032700001100004600"
    assert individual(dict(record, tak_role=None, cot_type="a-f-G-U-C-I")) == "10032700001101014600"
    assert individual(dict(record, tak_role=None, cot_type="a-f-G-U-C-R")) == "10032700001101034600"
    assert sitaware_layer._callsign(record, "U") == "Alpha (Cyan)" and sitaware_layer._callsign(dict(record, _ingress="x"), "U") == "Alpha"
    # force tracking goes to SitaWare through NFFI/FFI only: the NVG feed leaves a TAK user out, whatever the environment says
    monkeypatch.setenv("SITAWARE_TAK_USERS_NVG", "true")
    monkeypatch.setenv("SITAWARE_TAK_INDIVIDUAL_SCHEME", "2525d")
    assert sitaware_layer._left_out_of_nvg(dict(record, _ingress="tak_server"))
    sidc = sitaware_layer._friendly_unit_sidc
    marker = dict(record, tak_platform=None, tak_device=None, tak_role=None, tak_team=None)
    assert not sitaware_layer._left_out_of_nvg(dict(marker, _ingress="tak_server"))   # a placed marker stays in the feed
    assert sidc(marker) == "SFGPU-----*A***" and sidc(dict(marker, cot_type="a-f-G-U-C-I-Z")) == "SFGPUCIZ--*A***"
    assert sidc({"uid": "nffi", "cot_type": "a-f-G-U-C-I"}) == "SFGPU-----*****"       # not from TAK: as before
    assert sidc(dict(record, tak_role="Medic")) == "SFGPUSM---*A***" and sidc(record) == "SFGPUH----*A***"


def test_a_client_with_no_gps_fix_reports_0_0_and_is_not_a_track():
    event = _event("a-f-G-U-C")
    event.find("point").set("lat", "0.0")
    event.find("point").set("lon", "0.0")
    assert bridge._normalize_event(event) is None


def test_a_clients_last_position_is_repeated_until_its_own_stale_time():
    now = 1000.0
    known = {"A": ("t/a", {"uid": "A", "stale_s": 120.0, "lat_deg": 1.0}, now),
             "B": ("t/b", {"uid": "B", "stale_s": 30.0}, now - 100.0),          # spent 70 s ago
             "C": ("t/c", {"uid": "C"}, now - 10.0)}                              # no stale time: the default of 5 minutes
    due = {topic: record for topic, record in bridge._due_republish(known, now)}
    assert set(due) == {"t/a", "t/c"} and "B" not in known
    assert due["t/a"]["_ts"] == now and due["t/a"]["stale_s"] == 120.0 and due["t/a"]["lat_deg"] == 1.0
    assert due["t/c"]["stale_s"] == 290.0
    assert bridge._due_republish(known, now + 400.0) == [] and known == {}


def _frame(cot_type, detail, uid="ANDROID-1-9-1-1"):
    return ET.fromstring('<event version="2.0" uid="{}" type="{}" how="h-e" time="2026-10-13T13:00:00Z" start="2026-10-13T13:00:00Z" '
                         'stale="2026-10-13T13:05:00Z"><point lat="54.7" lon="25.3" hae="0" ce="10" le="10"/><detail>{}</detail></event>'
                         .format(uid, cot_type, detail))


def test_a_tak_emergency_frame_names_its_client_and_a_cancel_clears_it():
    alert = _frame("b-a-o-tbl", '<link uid="ANDROID-1" relation="p-p" type="a-f-G-U-C"/><emergency type="911 Alert">Alpha</emergency>')
    assert bridge._emergency(alert) == ("ANDROID-1", "911 Alert")
    assert bridge._emergency(_frame("b-a-o-tbl", ""))[0] == "ANDROID-1"                      # the uid suffix names the client
    assert bridge._emergency(_frame("b-a-o-can", '<emergency cancel="true"/>')) == ("ANDROID-1", None)
    assert bridge._emergency(_event("a-f-G-U-C")) is None and bridge._emergency(_event("t-x-d-d")) is None
    assert bridge._normalize_event(alert) is None                                              # still not a track of its own


class _Sender:
    peer_fingerprint = None


def _user(uid, tags):
    return {"_ingress": "tak_server", "uid": uid, "_tak_server": tags}


def test_a_tak_user_goes_to_the_other_tak_servers_never_back_to_its_own():
    a, b = bridge._server_tags(None, "10.0.0.1"), bridge._server_tags(None, "10.0.0.2")
    to_a = bridge.TakEchoGuard(_Sender(), [("10.0.0.1", 8087)], tls=False)
    assert not to_a.allow(_user("U-A", a), now=0) and not to_a.allow(_user("U-A", a), now=100)    # own server: never
    assert not to_a.allow(_user("U-B", b), now=0)                  # foreign: held first, so a federated twin can show up as ours
    assert to_a.allow(_user("U-B", b), now=to_a.HOLD_S)
    assert not to_a.allow({"_ingress": "tak_server", "uid": "OLD"}, now=100)   # untagged (older in leg): the old rule, not sent
    assert to_a.allow({"uid": "TEST-1"}, now=0)                    # not TAK ingress: untouched


def test_a_user_on_federated_tak_servers_is_never_sent_back_whatever_tag_comes_later():
    a, b = bridge._server_tags(None, "10.0.0.1"), bridge._server_tags(None, "10.0.0.2")
    to_a = bridge.TakEchoGuard(_Sender(), [("10.0.0.1", 8087)], tls=False)
    assert not to_a.allow(_user("FED", b), now=0)                  # B's copy first: held
    assert not to_a.allow(_user("FED", a), now=1)                  # then A's own copy: FED is A's user
    assert not to_a.allow(_user("FED", b), now=60)                 # B's copy never goes back to A


def test_with_tls_the_own_server_is_its_certificate_and_unknown_means_not_sent():
    import hashlib
    sender, der = _Sender(), b"certificate-der"
    from_a = bridge._server_tags(der, "10.9.9.9")                  # the in leg dialled another address of the same server
    guard = bridge.TakEchoGuard(sender, [("tak.example", 8089)], tls=True)
    foreign = bridge._server_tags(b"other-der", "10.0.0.2")
    assert not guard.allow(_user("X", foreign), now=100)           # before the handshake the own certificate is unknown: nothing relayed
    sender.peer_fingerprint = hashlib.sha256(der).hexdigest()       # what TcpSender records after the TLS handshake
    assert not guard.allow(_user("U", from_a), now=200) and not guard.allow(_user("U", from_a), now=900)
    assert not guard.allow(_user("X", foreign), now=300) and guard.allow(_user("X", foreign), now=300 + guard.HOLD_S)


def test_in_and_out_legs_of_one_server_with_different_port_or_tls_still_match():
    import hashlib
    der = b"tak-der"
    # in leg plain on 8087, out leg TLS on 8089, same host (TAK_INGEST_PORT / TAK_INGEST_TLS differ from the out leg)
    sender = _Sender()
    sender.peer_fingerprint = hashlib.sha256(der).hexdigest()
    out_tls = bridge.TakEchoGuard(sender, [("tak.lan", 8089)], tls=True)
    assert not out_tls.allow(_user("U1", bridge._server_tags(None, "tak.lan")), now=0)
    assert not out_tls.allow(_user("U1", bridge._server_tags(None, "tak.lan")), now=100)
    # in leg TLS, out leg plain, same host
    out_plain = bridge.TakEchoGuard(_Sender(), [("tak.lan", 8087)], tls=False)
    assert not out_plain.allow(_user("U2", bridge._server_tags(der, "tak.lan")), now=0)
    assert not out_plain.allow(_user("U2", bridge._server_tags(der, "tak.lan")), now=100)


class _Session:
    def __init__(self):
        self.puts = []

    def put(self, key, payload, **_):
        self.puts.append((key, payload))


def _drawing_event(cot_type, uid, detail):
    return ET.fromstring('<event version="2.0" uid="{}" type="{}" how="h-e" time="2026-12-16T10:00:00Z" start="2026-12-16T10:00:00Z" '
                         'stale="2027-12-16T10:00:00Z"><point lat="54.7" lon="25.1" hae="0"/><detail>{}</detail></event>'
                         .format(uid, cot_type, detail))


def test_a_tak_drawing_is_an_overlay_track_repeated_and_retracted_on_delete(monkeypatch):
    """A WinTAK drawing goes to the overlay topic (never air: u-d-f has "f" in the domain place), carries this server's tags so
    TakEchoGuard keeps it out of the same TAK, is repeated with the positions, and a TAK delete retracts exactly its key."""
    import json
    import threading
    import time
    published = []
    monkeypatch.setattr(bridge, "publish_dual", lambda session, topic, record, *a, **k: published.append((topic, record)))
    session, known, lock = _Session(), {}, threading.Lock()
    points = "".join('<link point="{},{},0"/>'.format(lat, lon) for lat, lon in ((54, 25), (54, 26), (55, 26), (54, 25)))
    bridge._ingest_drawing(session, _drawing_event("u-d-f", "draw-1", points), ["tag"], known, lock)
    [(topic, shape)] = published
    assert "/land/" in topic and topic.endswith("/unknown/overlay")
    assert shape["_tak_server"] == ["tag"] and shape["geometry"]["type"] == "Polygon" and "draw-1" in known
    assert bridge._due_republish(known, time.time())                    # repeated like a position
    bridge._ingest_drawing(session, _drawing_event("t-x-d-d", "del-1", '<link uid="draw-1" type="u-d-f"/>'), ["tag"], known, lock)
    [(key, payload)] = session.puts
    assert "draw-1" not in known and json.loads(payload)["_delete"] is True and json.loads(payload)["uid"] == "draw-1"
    assert "/unknown/overlay/" in key and key.endswith("/tracks/v1")
    bridge._ingest_drawing(session, _drawing_event("t-x-d-d", "del-2", '<link uid="ANDROID-9" type="a-f-G"/>'), ["tag"], known, lock)
    assert len(session.puts) == 1                                       # a position's delete is not ours to retract


def test_the_delete_of_a_tak_drawing_does_not_go_back_to_the_server_it_came_from(monkeypatch):
    """Seen with a real TAK Server: the delete carried no TAK tags, so the output sent the user their own delete back."""
    import json
    import threading
    monkeypatch.setattr(bridge, "publish_dual", lambda *a, **k: None)
    session, known, lock = _Session(), {}, threading.Lock()
    points = "".join('<link point="{},{},0"/>'.format(lat, lon) for lat, lon in ((54, 25), (54, 26), (55, 26), (54, 25)))
    own = bridge._server_tags(None, "tak-a")
    bridge._ingest_drawing(session, _drawing_event("u-d-f", "draw-1", points), own, known, lock)
    bridge._ingest_drawing(session, _drawing_event("t-x-d-d", "del-1", '<link uid="draw-1" type="u-d-f"/>'), own, known, lock)
    tombstone = json.loads(session.puts[0][1])
    assert not bridge.TakEchoGuard(_Sender(), [("tak-a", 8089)], False).allow(tombstone, now=1000.0)
    other = bridge.TakEchoGuard(_Sender(), [("tak-b", 8089)], False)
    other.allow(tombstone, now=1000.0)
    assert other.allow(tombstone, now=1000.0 + other.HOLD_S)          # another TAK server still hears it


def test_tak_drawings_survive_a_restart_of_the_input(tmp_path):
    # TAK Server never sends a stored drawing again: a restart forgot every TAK drawing until its author sent it again (2026-12-16)
    path = str(tmp_path / "drawings.json")
    shape = {"uid": "D1", "geometry": {"type": "Polygon", "coordinates": [[[10, 50], [10.1, 50], [10, 50.1], [10, 50]]]}, "stale_s": 86400}
    known = {"D1": ("t/overlay", shape, 1000.0), "U1": ("t/eud", {"uid": "U1", "stale_s": 300}, 1000.0),
             "OLD": ("t/overlay", dict(shape, uid="OLD", stale_s=10), 1000.0)}
    bridge._save_drawings(known, path)
    back = {}
    assert bridge._load_drawings(back, 2000.0, path) == 1 and list(back) == ["D1"]   # positions are not kept, a stale drawing is dropped
    assert back["D1"][2] == 1000.0                                                    # its own age, not a fresh day
    assert oct(os.stat(path).st_mode & 0o777) == "0o640"
    assert bridge._load_drawings({}, 0.0, str(tmp_path / "missing.json")) == 0
