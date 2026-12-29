"""Relay bridge: peer keys relayed unchanged into the peer's own space, never into our own radar input (2026-11-10)."""

import importlib
import pathlib
import sys

import pytest

ROOT = pathlib.Path(__file__).resolve().parents[1]
for sub in ("compose", "compose/control", "compose/generated", "compose/generated/protocols", "compose/bridges/vendors/random", "compose/bridges/vendors/asterix"):
    sys.path.insert(0, str(ROOT / sub))

relay = importlib.import_module("relay_bridge")
OWN = "XX/ORG/gateway1"
CAT34, CAT1 = bytes([34, 0, 5, 1, 2]), bytes([1, 0, 4, 9])


def test_explicit_entries_are_named_and_empty_is_automatic():
    assert relay.parse_keys("") == []                                 # empty = automatic
    assert relay.parse_keys("pl=pl/replay/warta/asterix-raw/v1, de=de/x") == [("pl", "pl/replay/warta/asterix-raw/v1"), ("de", "de/x")]
    for bad in ("@/**", "Pl X=pl/x", "pl=a/b,pl=c/d", "pl=", "other/x"):
        with pytest.raises(ValueError):
            relay.parse_keys(bad)


def test_the_relay_puts_each_payload_where_the_ordinary_service_reads_it_never_in_our_own_root():
    """The relay decides the place; decoders know nothing of peers. ASTERIX -> <peer root>/raw/asterix/catN (the CAT decoders' input), JSON -> raw/ingest/<key>.
    Never our raw/asterix/catN (site file, release rules, merge)."""
    key = "pl/replay/warta/asterix-raw/v1"
    out = relay.destinations(key, CAT34 + CAT1, "pl", OWN, (), prefix="XX/ORG")
    assert out == [("XX/ORG/peer-pl/raw/asterix/cat34", CAT34), ("XX/ORG/peer-pl/raw/asterix/cat1", CAT1)]
    assert not any(dest.startswith(OWN + "/") for dest, _ in out)
    assert relay.destinations(key, b'{"a": 1}', "pl", OWN, (), prefix="XX/ORG") == [("XX/ORG/peer-pl/raw/ingest/" + key, b'{"a": 1}')]
    assert relay.peer_root("pl", "XX/ORG") == "XX/ORG/peer-pl"


NFFI = b'<?xml version="1.0"?><NFFIMessage xmlns="urn:nato:fft:protocols:nffi13"><track/></NFFIMessage>'
FFI = b'<mtf:FriendlyForceInformation xmlns:mtf="urn:nato:mtf:app-11(d):1:ffi"/>'
CAP = b'<alert xmlns="urn:oasis:names:tc:emergency:cap:1.2"><identifier>1</identifier></alert>'
COT = b'<event version="2.0" uid="x" type="a-f-G" time="2026-11-11T10:00:00Z" start="2026-11-11T10:00:00Z" stale="2026-11-11T10:05:00Z"><point lat="1" lon="2" hae="0" ce="1" le="1"/></event>'
NVG = b'<nvg xmlns="http://tide.act.nato.int/schemata/2008/10/nvg" version="2.0.2"/>'


def _sapient_envelope():
    from protocols.vendors.sapient import flex335
    return flex335._encode_bytes(2, b"node-1") + flex335._encode_bytes(10, b"")


@pytest.mark.parametrize("payload, kind, where", [
    (NFFI, "nffi", "raw/nffi/pl-a-b"), (FFI, "ffi", "raw/ffi/pl-a-b"), (CAP, "cap", "raw/cap/pl/a/b"),
    (COT, "cot", "raw/cot/pl-a-b"), (NVG, "nvg", "raw/nvg/pl-a-b"), (b"\x01\x02 not anything", "other", "raw/other/pl/a/b"),
])
def test_every_kind_of_peer_data_goes_to_the_place_that_reads_it_and_the_unknown_is_kept(payload, kind, where):
    got_kind, out = relay.route_payload("pl/a/b", payload, "pl", OWN, (), prefix="XX/ORG")
    assert got_kind == kind and out == [("XX/ORG/peer-pl/" + where, payload)]       # bytes unchanged, nothing dropped


def test_sapient_bare_or_framed_reaches_the_sapient_route_with_its_length_in_front():
    import struct
    bare = _sapient_envelope()
    framed = struct.pack("<I", len(bare)) + bare
    for payload in (bare, framed):
        kind, out = relay.route_payload("pl/sapient/x", payload, "pl", OWN, (), prefix="XX/ORG")
        assert kind == "sapient" and out == [("XX/ORG/peer-pl/raw/sapient/flex335/pl/sapient/x", framed)]


def test_a_stanag_payload_is_taken_by_the_variant_its_key_names():
    kind, out = relay.route_payload("pl/stanag-4609/cam1", b"\x00" * 10, "pl", OWN, (), prefix="XX/ORG")
    assert kind == "stanag4609" and out[0][0] == "XX/ORG/peer-pl/raw/stanag_4609/pl/stanag-4609/cam1"
    assert relay.route_payload("pl/other", b"\x00" * 10, "pl", OWN, (), prefix="XX/ORG")[0] == "other"


@pytest.mark.parametrize("key", [OWN + "/raw/ingest/pl/x", OWN, OWN + "/air/a/tracks/v1", "pl/@adv/x", "raw/asterix/cat34", "ctl/cmd", "_meta/streams", "a//b", "../x", "XX/ORG/peer-pl/air/x/tracks/v1"])
def test_what_must_never_be_relayed(key):
    assert relay.destinations(key, CAT34, "pl", OWN, (), prefix="XX/ORG") == []


def test_an_oversized_payload_is_refused():
    assert relay.destinations("pl/x", b"\0" * (relay.MAX_BYTES + 1), "pl", OWN, (), prefix="XX/ORG") == []


def test_roots_that_other_services_already_take_are_not_relayed_again():
    edge = "XX/UNIT/SITE-A-EDGE"
    assert relay.destinations(edge + "/raw/asterix/cat34", CAT34, "pl", OWN, (edge,)) == []
    assert relay.destinations("pl/x", CAT34, "pl", OWN, (edge,)) != []


def test_automatic_mode_names_a_peer_by_its_first_key_segment_or_its_alias_and_skips_our_own_prefix():
    assert relay.auto_name("pl/replay/warta/asterix-raw/v1", "XX/ORG") == "pl"
    assert relay.auto_name("Some_Peer/x", "XX/ORG") == "some-peer"
    assert relay.auto_name("XX/SP/SITE-A-EDGE/raw/x", "XX/ORG") == ""
    assert relay.auto_name("@/x", "XX/ORG") == ""
    aliases = relay.parse_aliases("0f1e2d3c4b5a69788796a5b4c3d2e1f0=partner-a, bad name=x, pl=Poland")
    assert aliases == {"0f1e2d3c4b5a69788796a5b4c3d2e1f0": "partner-a", "pl": "poland"}
    assert relay.auto_name("0f1e2d3c4b5a69788796a5b4c3d2e1f0/pol/x", "XX/ORG", aliases) == "partner-a"


def test_what_arrives_through_a_routerin_is_a_peer_named_by_its_own_segment():
    """A RouterIN gives each of our other forces <our prefix>/routerin<N>/<name>/**: under our prefix, but not our own data."""
    assert relay.auto_name("XX/ORG/routerin4/north/site-edge/air/adsb/civ/aircraft/a/1/tracks/v1", "XX/ORG") == "north"
    assert relay.auto_name("XX/ORG/routerin12/north/x", "XX/ORG", {"north": "brigade-n"}) == "brigade-n"
    assert relay.auto_name("XX/ORG/forces/north/site-edge/air/adsb/civ/aircraft/a/1/tracks/v1", "XX/ORG") == "north", "a force on several nodes"
    for ours in ("XX/ORG/forces/north", "XX/ORG/forces/share/north/x", "XX/ORG/forces/_meta/x", "XX/OTHER/forces/north/x"):
        assert relay.auto_name(ours, "XX/ORG") == "", ours
    for ours in ("XX/ORG/routerin4/share/north/x", "XX/ORG/routerin4/north", "XX/ORG/routerin4/_meta/x", "XX/ORG/routerinx/north/x", "XX/ORG/gateway4/routerin4/a/b",
                 "XX/OTHER/routerin4/north/x"):
        assert relay.auto_name(ours, "XX/ORG") == "", ours


TRACK = b'{"uid": "AIS-1", "lat_deg": 55.7, "lon_deg": 21.1}'
VIEW = "sea/ais/neutral/vessel/vessel/AIS-1"


@pytest.mark.parametrize("before", ["from/yy/navy/coast-edge/", "XX/ORG/routerin4/north/site-edge/", "pl/land/", ""])
def test_a_finished_track_of_our_own_format_is_not_translated_again(before):
    """A peer that runs the same program publishes finished tracks. Read as generic JSON a ship became a land marker without its speed."""
    kind, out = relay.route_payload(before + VIEW + "/tracks/v1", TRACK, "navy", OWN, (), prefix="XX/ORG")
    assert (kind, out) == ("view", [("XX/ORG/peer-navy/" + VIEW + "/tracks/v1", TRACK)])


@pytest.mark.parametrize("view", ["sapient", "proto", "asterix"])
def test_the_other_views_of_a_finished_track_are_marked_as_such(view):
    payload, expected = {"sapient": (_sapient_envelope(), "sapient"), "asterix": (CAT34, "asterix"), "proto": (b"\x01\x02", "other")}[view]
    kind, out = relay.route_payload("from/yy/navy/{}/{}/tracks/v1".format(VIEW, view), payload, "navy", OWN, (), prefix="XX/ORG")
    assert kind == expected and out
    assert relay.finished_view("from/yy/navy/{}/{}/tracks/v1".format(VIEW, view)) == view


@pytest.mark.parametrize("key", [
    "from/yy/navy/tracks/v1", "rom/billie/rps42-sim/tracks/v1",                  # a partner's own layout: generic JSON, as before
    "yy/air/trackfusion/suppress/neptun/unknown/x/tracks/v1",                    # a fusion announcement would hide our tracks
    "yy/raw/sea/ais/neutral/vessel/vessel/1/tracks/v1", "yy/sea/ais/neutral/ctl/vessel/1/tracks/v1", "yy/" + VIEW, "yy/land/x/status/incursions/tracks/v1"])
def test_only_the_layout_of_our_own_track_keys_is_a_finished_track(key):
    assert relay.finished_view(key) == ""
    assert relay.route_payload(key, TRACK, "yy", OWN, (), prefix="XX/ORG")[0] in ("json", "")


def test_the_second_view_of_a_track_is_left_out_only_when_the_peer_sends_the_first(monkeypatch):
    """publish_dual sends SAPIENT first, then JSON. Both drawn = two markers; a peer that may only send SAPIENT must still be seen."""
    now = [100.0]
    views = relay.PeerViews(clock=lambda: now[0])
    assert not views.wanted("navy", "sapient")            # just seen: wait and see whether JSON comes
    assert views.wanted("navy", "json") and views.wanted("navy", "")
    now[0] += 60
    assert not views.wanted("navy", "sapient") and not views.wanted("navy", "asterix")
    assert not views.wanted("army", "sapient")
    now[0] += relay.PeerViews.WAIT_S + 1
    assert views.wanted("army", "sapient") and not views.wanted("navy", "sapient")
    now[0] += relay.PeerViews.FORGET_S + 1
    assert views.wanted("navy", "sapient")                # no JSON for a long time: SAPIENT is all there is


class _Alive:
    returncode = None
    def poll(self): return None


def _peers(monkeypatch, **kwargs):
    peers = relay.Peers(compose_dir="/c")
    spawned = []
    peers._spawn = lambda name, service, argv: (spawned.append(service), _Alive())[1]
    return peers, spawned


def test_a_decoder_starts_only_when_a_frame_of_its_category_arrives_and_only_if_one_exists(monkeypatch):
    peers, spawned = _peers(monkeypatch)
    assert spawned == []                                              # nothing for a key that has sent nothing
    assert peers.ensure_cat("pl", 62) and peers.ensure_cat("pl", 62)
    assert spawned == ["peer-pl-cat62"]                               # any category with a route, once
    assert not peers.ensure_cat("pl", 3) and spawned == ["peer-pl-cat62"]     # no CAT-003 decoder: kept raw, counted as undecoded
    assert peers.commands["pl"]["peer-pl-cat62"][-1] == "cat62@zenoh" and peers.commands["pl"]["peer-pl-cat62"][1].endswith("transformer/main.py")


def test_a_peer_decoder_that_exits_is_restarted(monkeypatch):
    class Dead:
        returncode = 1
        def poll(self): return 1
    peers, spawned = _peers(monkeypatch)
    peers.ensure_cat("pl", 34)
    peers.children["pl"]["peer-pl-cat34"] = Dead()
    peers.watch()
    assert spawned == ["peer-pl-cat34", "peer-pl-cat34"] and isinstance(peers.children["pl"]["peer-pl-cat34"], _Alive)
    peers.watch()
    assert spawned == ["peer-pl-cat34", "peer-pl-cat34"]


def test_peers_over_the_limit_are_refused_logged_once_and_counted(monkeypatch, capsys):
    monkeypatch.setattr(relay, "MAX_PEERS", 2)
    peers, _ = _peers(monkeypatch)
    assert [peers.admit(n) for n in ("a", "b", "c", "c", "a")] == [True, True, False, False, True]
    assert capsys.readouterr().out.count("peer c refused") == 1
    peers.note("a", "json", 10)
    peers.note("a", "other", 5, undecoded=True)
    snap = peers.snapshot()
    assert snap["refused"] == {"c": 2} and snap["peers"]["a"]["samples"] == 2 and snap["peers"]["a"]["undecoded"] == 1
    assert snap["peers"]["a"]["kinds"] == {"json": 1, "other": 1} and snap["peers"]["a"]["bytes"] == 15



def test_a_finished_track_of_a_peer_reaches_the_map_as_what_it_is_and_tagged():
    """Relay, then translated-ingest, then the TAK table: a ship stays a ship, and its ids cannot take over ours."""
    import json

    from zenoh import KeyExpr
    from layers.vendors.tak import tak_layer
    ingest = importlib.import_module("translated_ingest_bridge")
    track = {"uid": "AIS-1", "mmsi": "230001000", "lat_deg": 55.7, "lon_deg": 21.1, "ground_speed_kt": 10, "_src": "ais", "_kind": "radar"}
    [(key, payload)] = relay.route_payload("XX/ORG/routerin4/north/site-edge/" + VIEW + "/tracks/v1", json.dumps(track).encode(), "north", OWN, (), prefix="XX/ORG")[1]
    ours = ingest.rewrite(key, "XX/ORG/peer-north")
    tagged = json.loads(ingest.tag_peer(payload, "north"))
    drawn = [cot for pattern, cot in tak_layer._TOPIC_COT.items() if KeyExpr(ingest.LOCAL_ROOT + "/" + pattern).includes(KeyExpr(ours))]
    assert drawn and drawn[0][0] == "a-n-S-X-L"
    assert tagged["ground_speed_kt"] == 10 and tagged["uid"] == "peer-north-AIS-1" and tagged["_src"].startswith("peer-north:")
    assert "mmsi" not in tagged and "_kind" not in tagged
