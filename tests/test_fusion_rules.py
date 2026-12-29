"""What is drawn, from the published radar, ADS-B and SAPIENT keys to the C2 markers: a drone is never drawn as an airliner, a target without a
transponder never vanishes behind one, and one target seen by two radars is still one marker (2026-12-22)."""
import json
import pathlib
import sys
from types import SimpleNamespace

import pytest

ROOT = pathlib.Path(__file__).resolve().parents[1]
for part in ("compose", "compose/control"):
    sys.path.insert(0, str(ROOT / part))

zenoh = pytest.importorskip("zenoh")
from layers.vendors.sitaware import sitaware_layer  # noqa: E402
from layers.vendors.tak import tak_layer  # noqa: E402
from translator.fusion import track_merge  # noqa: E402
from protocols.vendors.random import fusion  # noqa: E402
from protocols.vendors.random.output_gate import REMOVE, SHOW, OutputGate  # noqa: E402

R = fusion.TOPIC_ROOT
CAT48 = R + "/air/cat48/radar/unknown/aircraft/unknown/{}/tracks/v1"
CAT62 = R + "/air/cat62/radar/civ/aircraft/unknown/{}/tracks/v1"
ADSB = R + "/air/cat21/adsb/civ/aircraft/unknown/{}/tracks/v1"
SAPIENT = R + "/air/sapient/radar/unknown/{}/unknown/{}/tracks/v1"
TAK = R + "/air/tak/eud/friendly/uav/unknown/{}/tracks/v1"


def stated_kind(key):
    """What the engine writes on a track: the `kind` of the route output that made this key."""
    parts = key[len(R) + 1:].split("/")
    return "detection" if parts[1] == "sapient" else {"radar": "radar", "mlat": "mlat", "adsb": "adsb", "fused": "system"}.get(parts[2])


class Picture:
    """The fusion service and a C2 output on one in-memory fabric, with a clock of their own."""

    def __init__(self, monkeypatch):
        self.now, self.drawn = 1_700_000_000.0, {}
        for module in (fusion, track_merge):
            monkeypatch.setattr(module, "time", SimpleNamespace(time=lambda: self.now, monotonic=lambda: self.now))
        monkeypatch.setattr(fusion.TrackFuser, "_start_age_timer", lambda fuser: None)
        self.fuser, self.gate = fusion.TrackFuser(self, verbose=False), OutputGate("tak", "TAK")

    def put(self, key, payload, **_):
        key = str(key)
        sample = SimpleNamespace(key_expr=key, payload=payload if isinstance(payload, bytes) else str(payload).encode())
        if "/suppress/twin/" in key:
            self.gate.twins.on_sample(sample)
        track = self.gate.read(sample)
        if track is None or not key.endswith("/tracks/v1"):
            return
        hears = lambda topics: any(zenoh.KeyExpr(t).intersects(zenoh.KeyExpr(key)) for t in topics)  # noqa: E731
        if hears(fusion._RADAR_TOPICS):
            self.fuser.on_radar(sample)
        if hears(fusion._ADSB_TOPICS):
            self.fuser.on_adsb(sample)
        self.fuser.on_any_track(sample)
        verdict, track = self.gate.judge(track, key)
        if verdict == REMOVE:
            self.drawn.pop(tak_layer._uid(track), None)
        elif verdict == SHOW:
            uid = tak_layer._uid(track)
            assert uid == sitaware_layer._uid(track)                   # both C2 outputs name the marker the same way
            self.drawn[uid] = (self.now, track)

    def fly(self, *targets, seconds=30):
        """Every target reports once a second: (key, track, metres east per second)."""
        for _ in range(seconds):
            self.now += 1.0
            for key, track, east in targets:
                track["lon_deg"] += east / 64_300.0                    # metres per degree of longitude at 54.7 N
                self.put(key.format(track.get("uid") or track.get("icao24")) if key.count("{}") == 1 else key,
                         json.dumps({"_kind": stated_kind(key), **track, "_ts": self.now}).encode())
        return self

    def markers(self) -> dict:
        return {uid: track for uid, (seen, track) in self.drawn.items() if self.now - seen < 10}


def plot(radar, number, lat, speed, alt=None, **more):
    """A CAT-048 track of radar SAC 1 / SIC `radar`, flying east."""
    track = {"_src": "ASTERIX CAT-48 Ed.1.32", "sac": 1, "sic": radar, "track_num": number, "uid": "1-{}-{}".format(radar, number),
             "radar_id": "CAT48-001-{:03d}-{:04d}".format(radar, number), "lat_deg": lat, "lon_deg": 25.3, "speed_ms": speed, "heading_deg": 90.0,
             "confirmed": True, **more}
    if alt is not None:
        track["alt_m"] = alt
    if track.get("icao24"):
        del track["uid"]
    return track


def airliner(lat=54.7, alt_ft=33000, **more):
    return {"_src": "ASTERIX CAT-21 Ed.2.7", "icao24": "4ca7b1", "callsign": "RYR123", "registration": "EI-DEMO", "lat_deg": lat, "lon_deg": 25.3,
            "alt_baro_ft": alt_ft, "speed_ms": 230.0, "heading_deg": 90.0, **more}


@pytest.fixture
def picture(monkeypatch):
    return Picture(monkeypatch)


def nameless(track):
    return not track.get("icao24") and not track.get("callsign") and not track.get("registration")


@pytest.mark.parametrize("alt", [300.0, None])
@pytest.mark.parametrize("speed", [30.0, 230.0])                       # a slow drone, and one that keeps up with the airliner
@pytest.mark.parametrize("north_m", [0, 150, 2200])
def test_a_drone_near_an_airliner_keeps_its_own_nameless_marker(picture, alt, speed, north_m):
    drone = plot(1, 7, 54.7 + north_m / 111_320.0, speed, alt)
    shown = picture.fly((CAT48, drone, speed), (ADSB, airliner(), 230.0)).markers()
    assert set(shown) == {"EFDI-RAD-CAT48-001-001-0007", "EFDI-ICAO-4CA7B1"}
    assert nameless(shown["EFDI-RAD-CAT48-001-001-0007"])


@pytest.mark.parametrize("alt", [10000.0, None])
def test_a_dark_military_aircraft_escorting_an_airliner_stays_visible(picture, alt):
    # radar 1 reads the airliner's transponder, radar 2 sees only the aircraft beside it: same height, speed and course, 150 m away
    seen = plot(1, 3, 54.7, 230.0, 10000.0, icao24="4ca7b1", callsign="RYR123", squawk="4512")
    dark = plot(2, 9, 54.70135, 230.0, alt)
    shown = picture.fly((CAT48, seen, 230.0), (CAT48, dark, 230.0), (ADSB, airliner(), 230.0)).markers()
    assert set(shown) == {"EFDI-ICAO-4CA7B1", "EFDI-RAD-CAT48-001-002-0009"} and nameless(shown["EFDI-RAD-CAT48-001-002-0009"])


@pytest.mark.parametrize("alt", [9000.0, None])
def test_a_dark_aircraft_seen_by_two_radars_is_one_nameless_marker(picture, alt):
    first, second = plot(1, 5, 54.7, 240.0, alt), plot(2, 8, 54.7006, 243.0, alt)
    shown = picture.fly((CAT48, first, 240.0), (CAT48, second, 240.0)).markers()
    assert len(shown) == 1 and nameless(next(iter(shown.values())))
    # the radar whose copy is shown loses it: the other one's takes over
    kept = next(iter(shown.values()))["sic"]
    left = second if kept == 1 else first
    shown = picture.fly((CAT48, left, 240.0), seconds=60).markers()
    assert [t["sic"] for t in shown.values()] == [left["sic"]]


def test_two_dark_aircraft_one_per_radar_are_two_markers(picture):
    for speed, alt, north in ((240.0, 6000.0, 0), (200.0, None, 0), (240.0, None, 900)):
        shown = picture.fly((CAT48, plot(1, 5, 54.7, 240.0, 9000.0 if alt else None), 240.0),
                            (CAT48, plot(2, 8, 54.7 + north / 111_320.0, speed, alt), 240.0)).markers()
        assert len(shown) == 2, (speed, alt, north)


def test_a_speed_that_is_no_number_never_counts_as_agreement(picture):
    shown = picture.fly((CAT48, plot(1, 5, 54.7, 240.0, 9000.0), 240.0), (CAT48, plot(2, 8, 54.7, float("nan"), 9000.0), 240.0)).markers()
    assert len(shown) == 2


def test_a_radar_track_gets_its_names_from_the_same_address_only(picture):
    known, other = plot(1, 3, 54.7, 230.0, 10058.0, icao24="4ca7b1"), plot(1, 4, 54.7003, 230.0, 10058.0, icao24="48a5c6", squawk="4512")
    shown = picture.fly((ADSB, airliner(squawk="4512"), 230.0), (CAT48, known, 230.0), (CAT48, other, 230.0)).markers()
    assert shown["EFDI-ICAO-4CA7B1"]["callsign"] == "RYR123" and shown["EFDI-ICAO-4CA7B1"]["sic"] == 1
    assert "callsign" not in shown["EFDI-ICAO-48A5C6"]                 # its own address, though near and on the same squawk


def test_a_squawk_names_a_radar_track_only_when_it_is_the_only_one_and_the_height_agrees(picture):
    def named(squawk, alt, *planes):
        shown = Picture.fly(picture, *[(ADSB, p, 230.0) for p in planes], (CAT48, plot(1, 6, 54.7004, 230.0, alt, squawk=squawk), 230.0), seconds=3)
        last = [t for _, t in shown.drawn.values() if t.get("track_num") == 6 and shown.now - _ < 1]
        picture.drawn.clear()
        picture.now += 100                                             # the aircraft of this case are forgotten
        return [t.get("callsign") for t in last]
    assert named("4512", 10058.0, airliner(squawk="4512")) == ["RYR123"]
    assert named("4512", 300.0, airliner(squawk="4512")) == [None]
    assert named("4512", None, airliner(squawk="4512")) == [None]
    assert named("7000", 10058.0, airliner(squawk="7000")) == [None]   # a code every VFR flight uses
    assert named("4512", 10058.0, airliner(squawk="4512"), airliner(squawk="4512", icao24="48a5c6", callsign="LOT9")) == [None]
    assert named("4512", 10058.0, airliner(squawk="2241")) == [None]   # it changed its code


def detection(obj, lat, alt, speed, node="N1", **more):
    return {"_src": "SAPIENT FLEX 335", "sapient_message_type": "detection_report", "uid": "sapient-{}-{}".format(node, obj), "sensor_id": node,
            "object_id": obj, "lat_deg": lat, "lon_deg": 25.3, "geo_alt_m": alt, "speed_ms": speed, "heading_deg": 90.0, **more}


def test_two_targets_of_one_sapient_sensor_are_two_markers(picture):
    shown = picture.fly((SAPIENT.format("uav", "D"), detection("DRONE", 54.7, 120.0, 20.0), 20.0),
                        (SAPIENT.format("aircraft", "A"), detection("PLANE", 54.71, 9000.0, 220.0), 220.0)).markers()
    assert set(shown) == {f"EFDI-UID-SAPIENT-N1-{target}" for target in ("DRONE", "PLANE")}


def test_other_systems_are_never_joined_by_position(picture):
    shown = picture.fly((CAT48, plot(1, 7, 54.7, 20.0, 120.0), 20.0), (SAPIENT.format("uav", "D"), detection("D", 54.7, 120.0, 20.0), 20.0),
                        (TAK, {"_src": "tak", "uid": "UAV-OP-1", "lat_deg": 54.7, "lon_deg": 25.3, "alt_m": 120.0, "speed_ms": 20.0,
                               "heading_deg": 90.0}, 20.0)).markers()
    assert len(shown) == 3


def test_a_fusion_node_says_which_detections_its_track_is_made_of(picture):
    def drawn(alt, **link):
        fused = detection("F", 54.7001, 130.0, 21.0, node="DMM", sapient_associated_detections=[{"node_id": "N1", "object_id": "D", **link}])
        shown = picture.fly((SAPIENT.format("uav", "D"), detection("D", 54.7, alt, 20.0), 20.0), (SAPIENT.format("uav", "F"), fused, 20.0)).markers()
        picture.drawn.clear()
        picture.now += 60
        return sorted(uid.rsplit("-", 1)[-1] for uid in shown)
    assert drawn(120.0) == ["F"]                                       # the fused track stands for it
    assert drawn(120.0, association_type="no_relation") == drawn(120.0, association_type="parent") == ["D", "F"]
    assert drawn(9000.0) == ["D", "F"]                                 # the node is wrong: 9 km of height between them


def test_a_drone_that_carries_the_id_of_an_airliner_is_not_hidden_behind_it(picture):
    # a loose copy whose id or call sign reads like the airliner's is its twin - unless its source calls it a drone or it flies far below
    for more in ({"alt_m": 200.0}, {"target_type": "uav"}):
        copy = {"_src": "mqtt", "uid": "4CA7B1", "callsign": "RYR123", "lat_deg": 54.7, "lon_deg": 25.3, **more}
        shown = picture.fly((ADSB, airliner(), 230.0), (R + "/air/mqtt/json/unknown/aircraft/unknown/{}/tracks/v1", copy, 0.0), seconds=5).markers()
        assert len(shown) == 2, more
        picture.drawn.clear()


def test_the_spelling_of_an_identifier_never_makes_two_aircraft_of_one(picture):
    radar = plot(1, 3, 54.7, 230.0, 10058.0, icao24="0x4CA7B1", callsign="RYR123__")
    shown = picture.fly((CAT48, radar, 230.0), (ADSB, airliner(icao24="4CA7B1 "), 230.0)).markers()
    assert set(shown) == {"EFDI-ICAO-4CA7B1"} and shown["EFDI-ICAO-4CA7B1"]["icao24"].strip().lower() == "4ca7b1"
    picture.drawn.clear()
    picture.now += 100
    nobody = [plot(1, n, 54.7 + n / 10, 230.0, 10058.0, icao24="000000", uid="1-1-{}".format(n)) for n in (4, 5)]
    shown = picture.fly(*[(CAT48, {**t, "uid": "1-1-{}".format(t["track_num"])}, 230.0) for t in nobody]).markers()
    assert len(shown) == 2                                              # two aircraft without an address used to be one marker


def test_a_peers_copy_with_the_same_address_is_ours_even_when_it_names_the_flight_otherwise(picture):
    from bridges.vendors.random.translated_ingest_bridge import tag_peer
    peer = json.loads(tag_peer(json.dumps(airliner(icao24="4CA7B1", callsign="FR123")).encode(), "xx-demo"))
    shown = picture.fly((ADSB, airliner(), 230.0), (ADSB, peer, 230.0)).markers()
    assert set(shown) == {"EFDI-ICAO-4CA7B1"}


def test_a_radar_track_from_a_router_that_states_no_kind_is_still_drawn_but_takes_no_names(picture):
    # an edge router with older code: CAT-48 is drawn only from fusion's own key, so fusion must pass it on
    shown = picture.fly((CAT48, plot(1, 7, 54.7, 230.0, 10058.4, squawk="4512", _kind=None), 230.0), (ADSB, airliner(squawk="4512"), 230.0)).markers()
    assert set(shown) == {"EFDI-RAD-CAT48-001-001-0007", "EFDI-ICAO-4CA7B1"} and nameless(shown["EFDI-RAD-CAT48-001-001-0007"])
