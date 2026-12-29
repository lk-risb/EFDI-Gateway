"""Edge-translated tracks are adopted unchanged; what the edge keeps raw is never adopted; the gateway does not decode a translating edge's raw again."""

import importlib
import pathlib
import sys

ROOT = pathlib.Path(__file__).resolve().parents[1]
for sub in ("compose", "compose/control", "compose/bridges/vendors/random", "compose/bridges/vendors/asterix"):
    sys.path.insert(0, str(ROOT / sub))

ingest = importlib.import_module("translated_ingest_bridge")

EDGE = "XX/UNIT/SITE-A-INTER"
OWN = "XX/ORG/gateway1"


def test_a_track_view_moves_to_the_gateway_root_with_its_path():
    key = EDGE + "/air/096-231/radar/unknown/aircraft/unknown/x-1/tracks/v1"
    assert ingest.rewrite(key, EDGE, OWN) == OWN + "/air/096-231/radar/unknown/aircraft/unknown/x-1/tracks/v1"
    assert ingest.rewrite(EDGE + "/air/a/b/x-1/sapient/tracks/v1", EDGE, OWN) == OWN + "/air/a/b/x-1/sapient/tracks/v1"
    assert ingest.rewrite(EDGE + "/air/a/b/x-1/proto/tracks/v1", EDGE, OWN) == OWN + "/air/a/b/x-1/proto/tracks/v1"


def test_raw_control_reports_admin_space_and_other_keys_are_not_adopted():
    for tail in ("raw/asterix/cat48", "ctl/cmd", "_meta/streams", "air/a/b/_history/tracks/v1", "air/@/x/tracks/v1", "air/a/b/c/health/v1",
                 "air/../x/tracks/v1", "tracks/v1", "air//x/tracks/v1"):
        assert ingest.rewrite(EDGE + "/" + tail, EDGE, OWN) is None, tail


def test_only_keys_under_the_listed_root_and_never_the_own_root_are_adopted():
    assert ingest.rewrite("XY/OTHER/air/a/b/x/tracks/v1", EDGE, OWN) is None
    assert ingest.rewrite(EDGE + "x/air/a/b/x/tracks/v1", EDGE, OWN) is None       # a longer name that merely starts the same
    assert ingest.rewrite(OWN + "/air/a/b/x/tracks/v1", OWN, OWN) is None            # no loop


def test_a_json_view_with_a_radar_polar_field_is_refused_and_a_clean_one_is_not():
    from protocols.vendors.random.radar_privacy import TRACK_POLAR_FIELDS
    assert ingest.acceptable(b'{"uid": "a", "lat_deg": 1.0}', "application/json")
    field = TRACK_POLAR_FIELDS[0]
    assert not ingest.acceptable(('{"uid": "a", "%s": 12.5}' % field).encode(), "application/json")
    assert ingest.acceptable(b"\x08\x01binary-view", "application/protobuf")           # a binary view is passed unchanged
    assert not ingest.acceptable(b"x" * (ingest.MAX_BYTES + 1), "")


def test_asterix_bridge_leaves_a_translating_edge_alone(monkeypatch):
    monkeypatch.setenv("ASTERIX_ZENOH_UPSTREAM_ROOT", "XX/UNIT/EDGE-A,XX/UNIT/EDGE-B")
    monkeypatch.setenv("EDGE_TRANSLATES_ROOTS", "XX/UNIT/EDGE-B/")
    sys.modules.pop("asterix_bridge", None)
    bridge = importlib.import_module("asterix_bridge")
    assert bridge.UPSTREAM_ROOTS == ["XX/UNIT/EDGE-A"]
    assert bridge.TRANSLATED_ROOTS == {"XX/UNIT/EDGE-B"}
    sys.modules.pop("asterix_bridge", None)


def test_a_peer_root_is_recognised_and_its_json_track_is_tagged():
    """A relay-bridge peer feed: the C2s must see where the track came from, and its uid must not collide with one of ours (2026-11-10)."""
    import json
    assert ingest.peer_name("XX/ORG/peer-pl") == "pl"
    assert ingest.peer_name("XX/UNIT/SITE-A-INTER") == ""
    tagged = json.loads(ingest.tag_peer(b'{"uid": "RADAR-1-2-7", "_src": "ASTERIX CAT-48", "lat": 54.1}', "pl"))
    assert tagged["_src"] == "peer-pl:ASTERIX CAT-48" and tagged["peer"] == "pl" and tagged["uid"] == "peer-pl-RADAR-1-2-7" and tagged["lat"] == 54.1
    assert "_kind" not in json.loads(ingest.tag_peer(b'{"uid": "1", "_kind": "radar", "sac": 1, "sic": 2}', "pl"))      # a peer cannot say a radar measured it
    assert ingest.tag_peer(b"\x0a\x03abc", "pl") is None          # a protobuf view cannot be tagged: not adopted
    assert ingest.tag_peer(b"[1]", "pl") is None
