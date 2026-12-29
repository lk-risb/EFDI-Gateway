"""ASTERIX framing (relay_bridge) and per-category validation."""

import struct
import sys
from pathlib import Path

import importlib
import json
import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "compose"))
sys.path.insert(0, str(ROOT / "compose" / "control"))
sys.path.insert(0, str(ROOT / "compose" / "bridges" / "vendors" / "random"))
sys.path.insert(0, str(ROOT / "compose" / "protocols"))
sys.path.insert(0, str(ROOT / "tools"))

import asterix_probe  # noqa: E402
import relay_bridge as bridge  # noqa: E402


def frame(category: int, payload: bytes) -> bytes:
    return bytes([category]) + struct.pack(">H", len(payload) + 3) + payload


def test_mixed_datagram_is_split_into_complete_unchanged_frames():
    cat34 = frame(34, b"\x80\x01\x02")
    cat48 = frame(48, b"\x80\x03\x04")

    assert bridge.split_asterix_datagram(cat34 + cat48) == [
        (34, cat34),
        (48, cat48),
    ]


@pytest.mark.parametrize(
    "datagram",
    [b"", b"\x22\x00", b"\x22\x00\x02", b"\x22\x00\x06\x80"],
)
def test_malformed_datagram_is_rejected_as_a_whole(datagram):
    with pytest.raises(ValueError):
        bridge.split_asterix_datagram(datagram)


def _route(category: int):
    """What translator/engine.py does with the data blocks of one category: the route's decoder, then its transforms. Returns feed(payload) ->
    [(topic, record, output spec)]; the decoder lives across calls (CAT-34 remembers sites)."""
    from translator import checks, engine
    route = engine.load_routes()["cat{}".format(category)]
    decoder = engine.new_decoder(route)
    transforms = checks.make_transforms(route.get("transforms", []), "R", None)
    return lambda payload, block=None: engine.process(route, "peer", block or frame(category, payload), "R", {}, decoder, specs=True, transforms=transforms)


@pytest.mark.parametrize("category", [10, 20, 21, 34, 48, 62])
def test_each_category_decoder_accepts_only_its_exact_data_block(category, monkeypatch):
    module = importlib.import_module("protocols.vendors.asterix.cat")
    seen = []
    monkeypatch.setitem(module.CATEGORIES, category, lambda payload, options, state: seen.append(payload) or [])
    decoder = module.new_decoder({"category": str(category)})
    payload = b"\x80\x01\x02"
    valid = frame(category, payload)
    decoder.decode(valid, "peer")
    decoder.decode(frame((category + 1) % 256, payload), "peer")        # another category on the same port or key
    decoder.decode(valid + b"\x00", "peer")                             # a header length that does not match
    assert seen == [payload]
    assert module.split_frames(bytearray(valid + valid[:2])) == [valid]  # a datagram is whole blocks; a tail that is not one is not decoded
    with pytest.raises(ValueError):
        module.new_decoder({"category": "999"})


def test_probe_extracts_first_frn_sac_sic():
    # FSPEC FRN1 set, no extension; Ixxx/010 follows as SAC/SIC.
    sample = frame(48, b"\x80\x93\x17")
    assert asterix_probe.extract_sac_sic(sample) == (0x93, 0x17)


def test_probe_reports_unknown_when_first_frn_is_absent():
    assert asterix_probe.extract_sac_sic(frame(48, b"\x40\x00\x00")) is None


def _radar_state(monkeypatch, tmp_path, visible=()):
    """Point the radar site/visibility files at a temp pod state directory."""
    from protocols.vendors.random import radar_privacy
    monkeypatch.setenv("POD_STATE_DIR", str(tmp_path))
    radar_privacy._cache.clear()
    if visible:
        (tmp_path / "integrations" / "radar").mkdir(parents=True)
        (tmp_path / "integrations" / "radar" / "visibility.json").write_text(
            json.dumps({"sensors": {k: True for k in visible}}))
    return radar_privacy


def test_cat48_uses_matching_cat34_site_for_polar_geolocation(monkeypatch, tmp_path):
    module = importlib.import_module("protocols.vendors.asterix.cat")
    privacy = _radar_state(monkeypatch, tmp_path)
    privacy.record_site(112, 64, 54.9701357, 24.0824175)       # what the CAT-34 route's radar_site transform writes
    plot = {"sac": 112, "sic": 64, "range_nm": 1.0, "azimuth_deg": 0.0, "squawk": "7000"}
    monkeypatch.setattr(module, "_cat48_decode_cat048_record", lambda data, pos, lat, lon: (dict(plot), len(data)))
    (topic, record, _spec), = _route(48)(b"\x01\x02")
    assert topic == "R/air/112-064/radar/unknown/aircraft"
    assert record["lat_deg"] > 54.9701357 and record["lon_deg"] == pytest.approx(24.0824175, abs=1e-5)


def test_cat48_does_not_use_a_different_radar_site(monkeypatch, tmp_path):
    module = importlib.import_module("protocols.vendors.asterix.cat")
    privacy = _radar_state(monkeypatch, tmp_path)
    privacy.record_site(1, 2, 54.0, 25.0)
    plot = {"sac": 112, "sic": 64, "range_nm": 2.0, "azimuth_deg": 90.0, "squawk": "7000"}
    monkeypatch.setattr(module, "_cat48_decode_cat048_record", lambda data, pos, lat, lon: (dict(plot), len(data)))
    assert _route(48)(b"\x01\x02") == []                       # a plot nobody can place is not published
    assert not module._cat48__locate(dict(plot), None) and module._cat48__locate(dict(plot), (54.0, 25.0))


def test_cat34_advertised_coverage_precedes_operator_fallback():
    module = importlib.import_module("protocols.vendors.asterix.cat")

    assert module._cat34__coverage_range_m(
        {"coverage_rho_end_nm": 25.0}, 200_000
    ) == (46_300, "advertised")
    assert module._cat34__coverage_range_m({}, 150_000) == (150_000, "configured")
    assert module._cat34__coverage_range_m({}, 0) == (None, None)


def test_cat34_keeps_live_site_position_per_sac_sic(monkeypatch, tmp_path):
    module = importlib.import_module("protocols.vendors.asterix.cat")
    _radar_state(monkeypatch, tmp_path, visible=("112-64", "112-65"))
    messages = iter([
        {"msg_type": "north_marker", "sac": 112, "sic": 64, "site_lat": 54.9, "site_lon": 24.1},
        {"msg_type": "north_marker", "sac": 112, "sic": 65, "site_lat": 55.1, "site_lon": 25.2},
        {"msg_type": "north_marker", "sac": 112, "sic": 64},
    ])
    monkeypatch.setattr(module, "_cat34_decode_cat034", lambda _data: next(messages))
    feed = _route(34)
    published = [record for payload in (b"first", b"second", b"first-again") for _topic, record, _spec in feed(payload)]
    assert [(item["sic"], item["sensor_name"], item["lat_deg"], item["lon_deg"]) for item in published] == [
        (64, "RADAR SAC112/SIC64", 54.9, 24.1),
        (65, "RADAR SAC112/SIC65", 55.1, 25.2),
        (64, "RADAR SAC112/SIC64", 54.9, 24.1),
    ]


def test_cat34_without_a_site_publishes_nothing(monkeypatch, tmp_path):
    module = importlib.import_module("protocols.vendors.asterix.cat")
    _radar_state(monkeypatch, tmp_path)
    monkeypatch.setenv("CAT34_RADAR_NAME", "VERA-NG")
    monkeypatch.setattr(module, "_cat34_decode_cat034", lambda _data: {"msg_type": "north_marker", "sac": 112, "sic": 64})
    feed = _route(34)
    assert feed(b"first") == [] and feed(b"second") == []


def test_cat34_emits_what_the_radar_sent_and_nothing_on_a_clock(monkeypatch, tmp_path):
    """The decoder adds no beam angle, no keepalive and no invented rotation period: those are the layers' (they draw). A north marker is a
    status with the radar's own rotation period; sector crossings are handed on only when the route option asks."""
    module = importlib.import_module("protocols.vendors.asterix.cat")
    _radar_state(monkeypatch, tmp_path, visible=("112-64",))
    messages = [{"msg_type": "north_marker", "sac": 112, "sic": 64, "site_lat": 54.9, "site_lon": 24.1, "rotation_s": 4.0, "tod_s": 100.0},
                {"msg_type": "sector_crossing", "sac": 112, "sic": 64, "sector_deg": 90.0},
                {"msg_type": "north_marker", "sac": 112, "sic": 64}]
    queue = list(messages)
    monkeypatch.setattr(module, "_cat34_decode_cat034", lambda _data: dict(queue.pop(0)))
    feed = _route(34)
    out = [feed(b"x") for _ in messages]
    assert [len(items) for items in out] == [1, 0, 1]
    first, last = out[0][0][1], out[2][0][1]
    assert first["rotation_s"] == 4.0 and first["radar_clock_s"] == 100.0 and first["msg_type"] == "north_marker"
    assert "rotation_s" not in last                                   # the radar did not send one: none is made up
    assert not {"sweep_azimuth_deg", "online_since", "speed_ms", "heading_deg"} & (first.keys() | last.keys())
    assert "threading" not in open(module.__file__, encoding="utf-8").read()

    monkeypatch.setenv("CAT34_SECTOR_CROSSINGS", "1")
    queue[:] = messages
    feed = _route(34)
    out = [feed(b"x") for _ in messages]
    assert [len(items) for items in out] == [1, 1, 1] and out[1][0][1]["sector_deg"] == 90.0


def test_cat34_status_hides_the_radar_site_unless_shown_on_c2(monkeypatch, tmp_path):
    module = importlib.import_module("protocols.vendors.asterix.cat")
    privacy = _radar_state(monkeypatch, tmp_path)
    monkeypatch.setattr(module, "_cat34_decode_cat034", lambda _data: {
        "msg_type": "north_marker", "sac": 112, "sic": 64, "site_lat": 54.9, "site_lon": 24.1, "rotation_s": 4.0,
        "coverage_rho_end_nm": 100.0})
    feed = _route(34)
    (topic, hidden, spec), = feed(b"x")
    assert topic == "R/land/112-064/radar/friendly/radar" and spec["json_only"] is True     # the typed views need a position
    assert not {"lat_deg", "lon_deg", "site_lat", "site_lon", "radar_range_m", "coverage_rho_end_nm"} & hidden.keys()
    assert hidden["rotation_s"] == 4.0 and hidden["sensor_id"] == "CAT34-112-64"      # health and the rotation period stay
    assert privacy.site_for(112, 64) == (54.9, 24.1)                                  # kept on this host for CAT-48

    (tmp_path / "integrations" / "radar" / "visibility.json").write_text(json.dumps({"sensors": {"112-64": True}}))
    privacy._cache.clear()
    (_topic, shown, spec), = feed(b"x")
    assert shown["lat_deg"] == 54.9 and shown["radar_range_m"] and "json_only" not in spec


def test_cat48_track_loses_range_and_azimuth_and_the_raw_view_unless_shown(monkeypatch, tmp_path):
    module = importlib.import_module("protocols.vendors.asterix.cat")
    privacy = _radar_state(monkeypatch, tmp_path)
    track = {"sac": 112, "sic": 64, "range_nm": 10.0, "azimuth_deg": 45.0, "cart_x_nm": 7.0, "cart_y_nm": 7.0,
             "lat_deg": 55.0, "lon_deg": 24.0, "squawk": "7000", "icao24": "abc123"}
    monkeypatch.setattr(module, "_cat48_decode_cat048_record", lambda data, pos, lat, lon: (dict(track), len(data)))
    feed = _route(48)

    (_topic, record, spec), = feed(b"\x01\x02")
    assert spec["_frame"] is None                                  # no raw view: it holds the polar position
    assert not {"range_nm", "azimuth_deg", "cart_x_nm", "cart_y_nm"} & record.keys()
    assert record["squawk"] == "7000"

    (tmp_path / "integrations" / "radar").mkdir(parents=True)
    (tmp_path / "integrations" / "radar" / "visibility.json").write_text(json.dumps({"sensors": {"112-64": True}}))
    privacy._cache.clear()
    (_topic, record, spec), = feed(b"\x01\x02")
    assert spec["_frame"] == frame(48, b"\x01\x02") and spec["native"] == {"protocol": "asterix", "profile": "cat048"}
    assert record["range_nm"] == 10.0


def test_a_missing_or_broken_visibility_file_means_hidden(monkeypatch, tmp_path):
    privacy = _radar_state(monkeypatch, tmp_path)
    assert privacy.show_on_c2(1, 2) is False
    (tmp_path / "integrations" / "radar").mkdir(parents=True)
    (tmp_path / "integrations" / "radar" / "visibility.json").write_text("{not json")
    privacy._cache.clear()
    assert privacy.show_on_c2(1, 2) is False
    (tmp_path / "integrations" / "radar" / "visibility.json").write_text(json.dumps({"sensors": {"1-2": "yes"}}))
    privacy._cache.clear()
    assert privacy.show_on_c2(1, 2) is False                         # only a literal true shows a radar


def test_the_other_monoradar_categories_hide_their_polar_fields(monkeypatch, tmp_path):
    module = importlib.import_module("protocols.vendors.asterix.cat")
    privacy = _radar_state(monkeypatch, tmp_path)
    assert "sweep_azimuth_deg" not in privacy.public_status({"sweep_azimuth_deg": 90.0, "rotation_s": 4.0, "lat_deg": 1.0}, False)

    msg = {"sac": 9, "sic": 8, "lat_deg": 55.0, "lon_deg": 24.0, "rho_nm": 5.0, "theta_deg": 10.0, "x_nm": 1.0, "y_nm": 2.0, "track_num": 7}
    monkeypatch.setattr(module, "_cat1_decode_cat001", lambda data, site_lat=None, site_lon=None: dict(msg))
    (_topic, record, _spec), = _route(1)(b"x")
    assert record == {"sac": 9, "sic": 8, "lat_deg": 55.0, "lon_deg": 24.0, "track_num": 7, "_kind": "radar", "_ts": record["_ts"], "_src": record["_src"]}

    target = {"sac": 9, "sic": 8, "msg_type": "target_report", "lat_deg": 55.0, "lon_deg": 24.0, "range_m": 900, "azimuth_deg": 3.0,
              "cart_x_m": 5, "cart_y_m": 6, "track_num": 1}
    monkeypatch.setattr(module, "_cat10_decode_cat010_record", lambda data, pos, lat, lon: (dict(target), len(data)))
    feed = _route(10)
    (topic, record, spec), = feed(b"\x01\x02")
    assert topic == "R/air/009-008/radar/civ/aircraft" and spec["_frame"] is None                         # and no raw view
    assert not {"range_m", "azimuth_deg", "cart_x_m", "cart_y_m"} & record.keys()

    (tmp_path / "integrations" / "radar").mkdir(parents=True)
    (tmp_path / "integrations" / "radar" / "visibility.json").write_text(json.dumps({"sensors": {"9-8": True}}))
    privacy._cache.clear()
    (_topic, record, spec), = feed(b"\x01\x02")
    assert record["range_m"] == 900 and spec["_frame"] == frame(10, b"\x01\x02")
