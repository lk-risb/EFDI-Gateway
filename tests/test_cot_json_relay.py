"""A partner's tak_cot envelope through the relay and the translator route, as the gateway runs them (Core only: it uses the relay)."""
import json
import pathlib
import sys

ROOT_DIR = pathlib.Path(__file__).resolve().parents[1] / "compose"
for sub in ("", "control", "generated", "bridges/vendors/random"):
    sys.path.insert(0, str(ROOT_DIR / sub))
import relay_bridge  # noqa: E402
from translator import engine  # noqa: E402

XML = ('<event version="2.0" uid="SIM-PL-ASTX-0-1-TN-3" type="a-u-A-M-F-Q" how="m-s" time="2026-11-12T13:44:27.828Z" '
       'start="2026-11-12T13:44:27.828Z" stale="2026-11-12T13:44:57.828Z"><point lat="53.248483" lon="24.088214" hae="4267.2" '
       'ce="9999999.0" le="9999999.0" /><detail><archive /><contact callsign="SIM-TN3-3522" /><track course="95.9" speed="200.0" /></detail></event>')
MSG = json.dumps({"kind": "tak_cot", "site_id": "partner-converter", "cot_uid": "SIM-PL-ASTX-0-1-TN-3", "cot_xml": XML, "synthetic": True}).encode()
ROOT = "XX/ORG/peer-from"


def test_the_relay_keeps_the_envelope_for_the_cot_json_route_and_the_route_makes_a_tagged_track():
    kind, out = relay_bridge.route_payload("from/xx-demo/partner-cot/v1", MSG, "from", root="XX/ORG", prefix="XX/ORG")
    assert kind == "cot-json", kind
    topic, data = out[0]
    assert "/raw/cot-json/" in topic and data == MSG
    route = engine.load_routes()["cot-json"]
    [(out_topic, record)] = engine.process(route, topic, data, ROOT, {"twin": lambda r: False, "echo": lambda r: False, "ghost": lambda r: False})
    assert out_topic.startswith(ROOT + "/air/cot/") and record["uid"] == "SIM-PL-ASTX-0-1-TN-3"
    assert record["simulated"] is True and record["lat_deg"] == 53.248483 and record["_ingress"] == "cot-json"


def test_over_real_zenoh_the_envelope_becomes_a_view_and_translated_ingest_tags_it():
    import json as _json
    import socket
    import time

    import pytest
    zenoh = pytest.importorskip("zenoh")
    import translated_ingest_bridge as ingest

    def session(listen=None, connect=None):
        config = zenoh.Config()
        config.insert_json5("mode", '"peer"')
        config.insert_json5("scouting/multicast/enabled", "false")
        config.insert_json5("scouting/gossip/enabled", "false")
        if listen:
            config.insert_json5("listen/endpoints", _json.dumps([listen]))
        if connect:
            config.insert_json5("connect/endpoints", _json.dumps([connect]))
        return zenoh.open(config)

    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        endpoint = "tcp/127.0.0.1:{}".format(probe.getsockname()[1])
    try:
        translator_session, other = session(listen=endpoint), session(connect=endpoint)
    except Exception as exc:  # noqa: BLE001
        pytest.skip("no local Zenoh link: {}".format(exc))
    seen = []
    try:
        watcher = other.declare_subscriber(ROOT + "/**/tracks/v1", lambda s: seen.append((str(s.key_expr), bytes(s.payload))))
        runner = engine.RouteRunner(translator_session, "cot-json", engine.load_routes()["cot-json"], ROOT, engine.zenoh_io())
        time.sleep(1.0)
        other.put(ROOT + "/raw/cot-json/from-xx-demo-partner-cot-v1", MSG)
        deadline = time.time() + 10
        while not any(p[:1] == b"{" for _, p in seen) and time.time() < deadline:
            time.sleep(0.1)
        assert seen, "no track view arrived"
        key, payload = next((k, p) for k, p in seen if p[:1] == b"{")      # the JSON view; SAPIENT and protobuf views are not adopted
        assert key.startswith(ROOT + "/air/cot/")
        assert all(ingest.tag_peer(p, "xx-demo") is None for k, p in seen if p[:1] != b"{")
        tagged = _json.loads(ingest.tag_peer(payload, "xx-demo"))
        assert tagged["_src"].startswith("peer-xx-demo:") and tagged["peer"] == "xx-demo"
        assert tagged["uid"] == "peer-xx-demo-SIM-PL-ASTX-0-1-TN-3" and tagged["simulated"] is True
        runner.close()
        watcher.undeclare()
    finally:
        other.close()
        translator_session.close()


def test_the_alias_names_the_peer_xx_demo_instead_of_from():
    aliases = relay_bridge.parse_aliases("from=xx-demo")
    assert aliases == {"from": "xx-demo"}
    assert relay_bridge.auto_name("from/xx-demo/partner-cot/v1", prefix="XX/ORG", aliases=aliases) == "xx-demo"
    assert relay_bridge.auto_name("from/xx-demo/partner-cot/v1", prefix="XX/ORG", aliases={}) == "xx-demo"
    assert relay_bridge.auto_name("from/org2/x/v1", prefix="xx/org/unit", aliases={}) == "org2"     # two countries under from/ stay two peers
    # from/xx/<org>/ is another organisation of our own country since 2026-12-10; our own share is from/xx/org/unit/ (the out leg's keys are
    # skipped by the in leg anyway)
    assert relay_bridge.auto_name("from/xx/partner-cot/v1", prefix="xx/org/unit", aliases={}) == "xx-partner-cot"
    # every organisation publishes from/<country>/<org>/ (2026-12-10): ours never, others as <country>-<org>
    assert relay_bridge.auto_name("from/xx/org/unit/partner-cot/v1", prefix="xx/org/unit", aliases={}) == ""
    assert relay_bridge.auto_name("from/xx/org/unit/share/xx-org2/x/v1", prefix="xx/org/unit", aliases={}) == ""
    assert relay_bridge.auto_name("from/xx/org2/tracks/v1", prefix="xx/org/unit", aliases={}) == "xx-org2"
    assert relay_bridge.auto_name("from/pl/org2/tracks/v1", prefix="xx/org/unit", aliases={}) == "pl-org2"
    assert relay_bridge.auto_name("xx/org/unit/gateway3/x", prefix="xx/org/unit", aliases={}) == ""


def test_a_peer_track_cannot_carry_our_marker_identity():
    import json as _json
    import translated_ingest_bridge as ingest
    tagged = _json.loads(ingest.tag_peer(b'{"uid":"1","icao24":"abc123","mmsi":"1","lat_deg":54.7,"lon_deg":25.3}', "xx-demo"))
    assert "icao24" not in tagged and "mmsi" not in tagged and tagged["peer_icao24"] == "abc123"
    assert tagged["uid"] == "peer-xx-demo-1"
    # an aircraft known only by its address (CAT-48, ADS-B) has no uid: the same marker wherever it flies, and still drawn as an airliner
    from layers.vendors.tak import tak_layer
    here, there = (_json.loads(ingest.tag_peer(_json.dumps({"icao24": "abc123", "lat_deg": lat, "lon_deg": 25.3}).encode(), "xx-demo")) for lat in (54.7, 54.8))
    ours = {"icao24": "abc123", "lat_deg": 54.7, "lon_deg": 25.3}
    assert tak_layer._uid(here) == tak_layer._uid(there) == "EFDI-UID-PEER-XX-DEMO-ABC123" != tak_layer._uid(ours)
    assert tak_layer._unknown_air_type(here) == tak_layer._unknown_air_type(ours)
