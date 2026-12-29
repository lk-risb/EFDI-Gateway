"""relay_bridge out leg: tracks go out as "tak_cot" envelopes that the decoder reads back; peer data is never sent back; deletes are not rate limited."""
import json
import os
import pathlib
import sys
import types

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1] / "compose"))
sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1] / "compose" / "control"))
sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1] / "compose" / "bridges" / "vendors" / "random"))
os.environ["RELAY_OUT"] = "from/xx/org/partner-cot/v1"
os.environ["RELAY_OUT_PING"] = "from/xx/org/linkcheck/v1"
from protocols.vendors.tak import cot_json  # noqa: E402
import importlib  # noqa: E402
import relay_bridge as _rb  # noqa: E402
import relay_out as pcb  # noqa: E402
_rb = importlib.reload(_rb)   # another test file may have imported it first, without these env values

XML = ('<event version="2.0" uid="T-1" type="a-f-A" how="m-g" time="2026-11-12T13:44:27.828Z" start="2026-11-12T13:44:27.828Z" '
       'stale="2026-11-12T13:44:57.828Z"><point lat="54.6" lon="25.2" hae="100" ce="10" le="10"/><detail><contact callsign="X"/></detail></event>')
DEL = XML.replace("a-f-A", "t-x-d-d")


class Session:
    def __init__(self):
        self.puts = []

    def put(self, key, body, **kw):
        assert kw.get("congestion_control") is not None      # never the default: a blocking put stalls the relay
        self.puts.append((key, body))


def test_envelope_round_trips_through_the_decoder():
    body = cot_json.envelope(XML, "site-a", 7, "2026-11-12T13:44:27.830Z")
    doc = json.loads(body)
    assert (doc["kind"], doc["cot_uid"], doc["cot_type"], doc["sequence"], doc["synthetic"]) == ("tak_cot", "T-1", "a-f-A", 7, False)
    [(rec, _)] = cot_json.decode(body)
    assert rec["uid"] == "T-1" and abs(rec["lat_deg"] - 54.6) < 1e-9
    assert cot_json.envelope("<nope", "s", 1, "t") is None and cot_json.envelope("<x/>", "s", 1, "t") is None


def test_sender_limits_updates_per_uid_but_never_deletes():
    s = Session()
    sender = pcb.EnvelopeSender(s, "from/xx/org/partner-cot/v1", "site-a", 60)
    sender.send(XML)
    sender.send(XML)                       # same uid inside the interval: held
    sender.send(DEL)
    sender.send(DEL)
    sender.queue.join()
    assert [k for k, _ in s.puts] == ["from/xx/org/partner-cot/v1"] * 3
    assert [json.loads(b)["sequence"] for _, b in s.puts] == [1, 3, 4]


def test_a_peer_track_is_never_sent_back_and_a_delete_goes_out():
    out = []
    handler = pcb.out_handler("a-f-A", 60, lambda xml, *_: out.append(xml))
    key = "XX/ORG/gateway1/air/x/civ/aircraft/a/tracks/v1"
    sample = lambda d, k=key: types.SimpleNamespace(payload=json.dumps(d).encode(), key_expr=k)  # noqa: E731
    track = {"uid": "a", "lat_deg": 54.6, "lon_deg": 25.2, "_src": "fusion", "_ts": 1.0}
    handler(sample({**track, "_src": "peer-xx-demo:x"}))
    handler(sample({**track, "peer": "xx-demo"}))
    assert out == []
    handler(sample({"uid": "a", "_delete": True, "_ts": 1.0}))
    handler(sample(track, key.replace("/tracks/v1", "/sapient/tracks/v1")))     # a non-JSON view is skipped
    assert len(out) == 1 and 't-x-d-d' in out[0]


def test_the_out_keys_are_never_read_back_as_a_peer():
    assert not _rb.destinations("from/xx/org/partner-cot/v1", b"{}", "xx-org")
    assert _rb.destinations("from/xx/other/radar/v1", b"{}", "xx-other"), "another organisation of our country is a peer"


def test_a_source_held_back_from_partners_is_not_sent(tmp_path, monkeypatch):
    from protocols.vendors.random import release_rules
    monkeypatch.setenv("POD_STATE_DIR", str(tmp_path))
    (tmp_path / "integrations" / "release").mkdir(parents=True)
    (tmp_path / "integrations" / "release" / "rules.json").write_text(json.dumps({"rules": [{"source": "ingest:json:lt", "to": ["tak", "sitaware"]}]}))
    release_rules._cache = (0.0, 0.0, [])
    out = []
    handler = pcb.out_handler("a-f-A", 60, lambda xml, *_: out.append(xml))
    key = "XX/ORG/gateway1/air/x/civ/aircraft/a/tracks/v1"
    sample = lambda d: types.SimpleNamespace(payload=json.dumps(d).encode(), key_expr=key)  # noqa: E731
    handler(sample({"uid": "a", "lat_deg": 54.6, "lon_deg": 25.2, "_src": "ingest:json:lt", "_ts": 1.0}))
    assert out == []                                       # listed for tak and sitaware only
    handler(sample({"uid": "b", "lat_deg": 54.6, "lon_deg": 25.2, "_src": "fusion", "_ts": 1.0}))
    assert len(out) >= 1                                   # no rule = goes everywhere
    release_rules._cache = (0.0, 0.0, [])


def test_a_twin_held_back_by_fusion_is_deleted_not_sent():
    out = []

    gate = pcb.out_gate("partner")
    gate.twins.hold("dup", {})
    handler = pcb.out_handler("a-f-A", 60, lambda xml, *_: out.append(xml), gate)
    key = "XX/ORG/gateway1/air/x/civ/aircraft/a/tracks/v1"
    sample = lambda d: types.SimpleNamespace(payload=json.dumps(d).encode(), key_expr=key)  # noqa: E731
    handler(sample({"uid": "dup", "lat_deg": 54.6, "lon_deg": 25.2, "_src": "fusion", "_ts": 1.0}))
    assert len(out) == 1 and "t-x-d-d" in out[0]
    handler(sample({"uid": "ok", "lat_deg": 54.6, "lon_deg": 25.2, "_src": "fusion", "_ts": 1.0}))
    assert len(out) >= 2 and "t-x-d-d" not in out[1]


def test_targets_from_file_each_with_its_own_release_name(tmp_path, monkeypatch):
    monkeypatch.delenv("RELAY_OUT", raising=False)
    f = tmp_path / "t.json"
    f.write_text(json.dumps({"targets": [
        {"name": "Partner-a", "key": "from/xx/org/partner-cot/v1", "ping": "from/xx/org/linkcheck/v1", "site": "site-a"},
        {"name": "partner-b", "key": "/from/xx/org/partner-b/v1/", "min_s": 5},
        {"name": "partner-a", "key": "dup/v1"},                    # same name twice: skipped
        {"name": "x", "key": "k", "format": "nope"},            # unknown format: skipped
        {"name": "Bad Name", "key": "k"}]}))
    got = pcb.load_targets(str(f))
    assert [t["name"] for t in got] == ["partner-a", "partner-b"]
    assert [t["release"] for t in got] == ["out-partner-a", "out-partner-b"] and got[1]["key"] == "from/xx/org/partner-b/v1" and got[1]["min_s"] == 5
    assert pcb.own_keys(got) == {"from/xx/org/partner-cot/v1", "from/xx/org/linkcheck/v1", "from/xx/org/partner-b/v1"}
    assert pcb.load_targets(str(tmp_path / "missing.json")) == []         # no file, no env = no out leg


def test_the_old_env_variables_make_one_target_named_partner(tmp_path, monkeypatch):
    monkeypatch.setenv("RELAY_OUT", "from/xx/org/partner-cot/v1")
    monkeypatch.setenv("RELAY_OUT_PING", "from/xx/org/linkcheck/v1")
    [t] = pcb.load_targets(str(tmp_path / "missing.json"))
    assert (t["name"], t["release"], t["ping"], t["format"]) == ("partner", "partner", "from/xx/org/linkcheck/v1", "tak_cot")


def test_each_target_is_held_back_by_its_own_release_name(tmp_path, monkeypatch):
    from protocols.vendors.random import release_rules
    monkeypatch.setenv("POD_STATE_DIR", str(tmp_path))
    (tmp_path / "integrations" / "release").mkdir(parents=True)
    (tmp_path / "integrations" / "release" / "rules.json").write_text(json.dumps({"rules": [{"source": "ingest:json:lt", "to": ["tak", "out-partner-a"]}]}))
    release_rules._cache = (0.0, 0.0, [])
    key = "XX/ORG/gateway1/air/x/civ/aircraft/a/tracks/v1"
    sample = types.SimpleNamespace(payload=json.dumps({"uid": "a", "lat_deg": 54.6, "lon_deg": 25.2, "_src": "ingest:json:lt", "_ts": 1.0}).encode(), key_expr=key)
    a, b = [], []
    pcb.out_handler("a-f-A", 60, lambda xml, *_: a.append(xml), pcb.out_gate("out-partner-a"))(sample)
    pcb.out_handler("a-f-A", 60, lambda xml, *_: b.append(xml), pcb.out_gate("out-partner-b"))(sample)
    assert len(a) >= 1 and b == []              # released to Partner-a, held back from partner b
    release_rules._cache = (0.0, 0.0, [])


def test_a_target_nobody_can_use_is_left_out_and_the_others_get_the_defaults(tmp_path, monkeypatch, capsys):
    path = tmp_path / "targets.json"
    good = {"name": "Alpha", "key": "/from/xx/org/share/v1/"}
    path.write_text(json.dumps({"targets": [good, {**good, "key": "other"}, {"name": "beta"}, {"name": "gamma", "key": " / "}, {"name": "../up", "key": "k"},
                                            {"name": "delta", "key": "k", "format": "pictures"}, {"name": "epsilon", "key": "k", "min_s": "soon"}, "junk",
                                            {"name": "zeta", "key": "z", "site": "s", "min_s": 5, "release": "partner", "ping": "/p/"}]}))
    monkeypatch.delenv("RELAY_OUT")
    alpha, zeta = pcb.load_targets(str(path))
    assert alpha == {"name": "alpha", "key": "from/xx/org/share/v1", "format": "tak_cot", "ping": "", "site": "efdi", "min_s": 1.0, "release": "out-alpha"}
    assert (zeta["site"], zeta["min_s"], zeta["release"], zeta["ping"]) == ("s", 5.0, "partner", "p")
    assert capsys.readouterr().out.count("skipped") == 7
    assert pcb.load_targets(str(tmp_path / "none.json")) == []


def test_a_test_target_is_marked_as_not_real_for_a_partner():
    out = []
    handler = pcb.out_handler("a-u-A", 60, lambda xml, synthetic=False: out.append(synthetic))
    for more in ({}, {"test_target": True}, {"simulated": True}):
        track = {"uid": "a", "lat_deg": 54.6, "lon_deg": 25.2, "_src": "mlat", **more}
        handler(types.SimpleNamespace(payload=json.dumps(track).encode(), key_expr="xx/org/gateway1/land/x/tracks/v1"))
    assert out == [False, True, True]


def test_what_the_sender_remembers_is_bounded(monkeypatch):
    clock = [1000.0]
    monkeypatch.setattr(pcb.time, "time", lambda: clock[0])
    sender = pcb.EnvelopeSender(Session(), "k", "s", 1)
    sender.last = {f"old-{n}": 1000.0 for n in range(50000)}
    clock[0] += 301
    sender.send(XML)
    assert list(sender.last) == ["T-1"]
