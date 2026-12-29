"""Cross-source correlation for the C2 output: one target reported by two feeds is drawn once; partners still get every copy."""

import pathlib
import sys

ROOT = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "compose"))
sys.path.insert(0, str(ROOT / "compose" / "control"))

import pytest  # noqa: E402
from translator.fusion import track_merge  # noqa: E402
from translator.fusion.track_merge import About, Settings  # noqa: E402
from protocols.vendors.random.track_views import about  # noqa: E402

LIMITS = {}


class CrossSourceIndex(track_merge.CrossSourceIndex):
    """These tests are about the merge itself, with named sources in the key: every source counts as a radar. Which tracks may merge at all is
    tests/test_fusion_rules.py."""

    def __init__(self, enabled):
        super().__init__(Settings(enabled=enabled, **LIMITS))

    def radar_of(self, track, said):
        return "" if track.get("peer") else said.source

    def observe(self, track, now, key):
        return super().observe(track, now, About(**about(key)))


@pytest.fixture(autouse=True)
def _no_wait(request, monkeypatch):
    monkeypatch.setitem(LIMITS, "tick_s", 0.0)                 # place every report at once: the tests read the answer of each observe()
    if "confirm" not in request.node.name:
        monkeypatch.setitem(LIMITS, "confirm_s", 0.0)
        monkeypatch.setitem(LIMITS, "confirm_n", 1)

AIR_A = "EFDI/gateway1/air/radar-a/unknown/aircraft/unknown/"
AIR_B = "EFDI/gateway1/air/sapient/unknown/aircraft/unknown/"
LAND_A = "EFDI/gateway1/land/tak/friendly/unit/unknown/"
LAND_B = "EFDI/gateway1/land/sitaware/friendly/unit/unknown/"
LAND_C = "EFDI/gateway1/land/mqtt/unknown/unit/unknown/"


def tr(uid, lat, lon, **kw):
    return {"uid": uid, "lat_deg": lat, "lon_deg": lon, **kw}


def test_two_sources_one_target_one_marker_and_the_copy_that_declares_less_goes():
    index, now = CrossSourceIndex(True), 1000.0
    assert index.observe(tr("R1", 54.7000, 25.3000, speed_ms=100, heading_deg=90), now, AIR_A + "R1") == []
    # SAPIENT copy 60 m away, same heading/speed, declares nothing: it is the loser
    assert index.observe(tr("S9", 54.7000, 25.3009, speed_ms=100, heading_deg=92), now, AIR_B + "S9") == ["S9"]


def test_a_declared_affiliation_wins_over_an_undeclared_one():
    index, now = CrossSourceIndex(True), 1000.0
    index.observe(tr("U1", 54.7, 25.3), now, LAND_C + "U1")
    assert index.observe(tr("F1", 54.70003, 25.3), now, LAND_A + "F1") == ["U1"]          # the friendly TAK unit stays, the undeclared one goes


def test_same_source_neighbours_are_two_objects():
    index, now = CrossSourceIndex(True), 1000.0
    index.observe(tr("D1", 54.7, 25.3), now, LAND_C + "D1")
    assert index.observe(tr("D2", 54.70002, 25.3), now, LAND_C + "D2") == []


def test_far_apart_conflicting_affiliation_or_different_motion_do_not_merge():
    now = 1000.0
    index = CrossSourceIndex(True)
    index.observe(tr("A", 54.7, 25.3), now, LAND_A + "A")
    assert index.observe(tr("B", 54.72, 25.3), now, LAND_C + "B") == []                                        # 2 km apart
    index = CrossSourceIndex(True)
    index.observe(tr("A", 54.7, 25.3), now, LAND_A + "A")
    assert index.observe(tr("B", 54.7, 25.3), now, "EFDI/gateway1/land/x/hostile/unit/unknown/B") == []   # friendly vs hostile
    index = CrossSourceIndex(True)
    index.observe(tr("A", 54.7, 25.3, speed_ms=100, heading_deg=0), now, AIR_A + "A")
    assert index.observe(tr("B", 54.7, 25.3, speed_ms=100, heading_deg=180), now, AIR_B + "B") == []           # opposite headings


def test_three_sources_one_target_all_merge_into_one_marker():
    index, now = CrossSourceIndex(True), 1000.0
    index.observe(tr("A", 54.7, 25.3), now, LAND_A + "A")
    index.observe(tr("B", 54.70002, 25.30001), now, LAND_B + "B")
    out = index.observe(tr("C", 54.70001, 25.3), now, LAND_C + "C")
    assert sorted(out) == ["B", "C"]                                                # the first source's marker stays; the corroborating ones go
    assert index.describe("C") == {"keeper": "A", "source": "mqtt"} and index.describe("B")["source"] == "sitaware"


def test_one_source_with_two_tracks_in_the_group_means_two_targets():
    index, now = CrossSourceIndex(True), 1000.0
    index.observe(tr("A1", 54.70000, 25.3), now, LAND_A + "A1")
    index.observe(tr("A2", 54.70003, 25.3), now, LAND_A + "A2")                     # the same source reports two tracks 3 m apart: two targets
    assert index.observe(tr("B", 54.70001, 25.3), now, LAND_C + "B") == []
    assert index.observe(tr("A1", 54.70000, 25.3), now + 1, LAND_A + "A1") == []


def test_a_group_that_turns_ambiguous_is_released():
    index, now = CrossSourceIndex(True), 1000.0
    index.observe(tr("A", 54.7, 25.3), now, LAND_A + "A")
    assert index.observe(tr("B", 54.70002, 25.3), now, LAND_C + "B") == ["B"]
    index.observe(tr("A2", 54.70004, 25.3), now + 1, LAND_A + "A2")                 # a second track of A's source appears next to them
    assert index.observe(tr("B", 54.70002, 25.3), now + 2, LAND_C + "B") == []      # B is drawn again


def test_an_unknown_beside_an_icao_keyed_aircraft_stays_and_two_keyed_ones_are_left_alone():
    index, now = CrossSourceIndex(True), 1000.0
    index.observe(tr("48A5C6", 54.7, 25.3, icao24="48a5c6"), now, AIR_A + "48A5C6")
    # it may be a military aircraft with its transponder off: hidden behind the airliner until 2026-12-22
    assert index.observe(tr("LOOSE", 54.7001, 25.3), now, AIR_B + "LOOSE") == []
    index = CrossSourceIndex(True)
    index.observe(tr("48A5C6", 54.7, 25.3, icao24="48a5c6"), now, AIR_A + "48A5C6")
    assert index.observe(tr("4B1234", 54.7001, 25.3, icao24="4b1234"), now, AIR_B + "4B1234") == []


def test_stale_deleted_static_and_off_tracks_are_ignored():
    now = 1000.0
    index = CrossSourceIndex(True)
    index.observe(tr("A", 54.7, 25.3), now, LAND_A + "A")
    assert index.observe(tr("B", 54.7, 25.3), now + 120, LAND_C + "B") == []                      # A is older than the age limit
    index = CrossSourceIndex(True)
    index.observe(tr("A", 54.7, 25.3), now, LAND_A + "A")
    index.observe({"uid": "A", "_delete": True}, now, LAND_A + "A")
    assert index.observe(tr("B", 54.7, 25.3), now, LAND_C + "B") == []                            # deleted target is gone
    index = CrossSourceIndex(True)
    index.observe(tr("S1", 54.7, 25.3, sensor_id="s1"), now, LAND_A + "S1")
    assert index.observe(tr("S2", 54.7, 25.3, sensor_id="s2"), now, LAND_C + "S2") == []           # sensors are not targets
    assert CrossSourceIndex(False).observe(tr("A", 54.7, 25.3), now, LAND_A + "A") == []          # FUSION_CROSS_SOURCE=0


def test_a_standing_pair_does_not_flicker_at_the_gate_edge():
    index, now = CrossSourceIndex(True), 1000.0
    index.observe(tr("A", 54.7, 25.3), now, LAND_A + "A")
    assert index.observe(tr("B", 54.70002, 25.3), now, LAND_C + "B") == ["B"]
    # B drifts ~39 m (outside the 25 m gate, inside the 50 m hysteresis): still held back
    assert index.observe(tr("B", 54.70035, 25.3), now + 5, LAND_C + "B") == ["B"]


def test_confirm_a_pair_must_hold_before_the_weaker_copy_disappears(monkeypatch):
    monkeypatch.setitem(LIMITS, "confirm_s", 10.0)
    monkeypatch.setitem(LIMITS, "confirm_n", 3)
    index, now = CrossSourceIndex(True), 1000.0
    index.observe(tr("A", 54.7, 25.3), now, LAND_A + "A")
    assert index.observe(tr("B", 54.70002, 25.3), now, LAND_C + "B") == []                 # first report: still two markers
    index.observe(tr("A", 54.7, 25.3), now + 5, LAND_A + "A")
    assert index.observe(tr("B", 54.70002, 25.3), now + 5, LAND_C + "B") == []             # only 5 s
    index.observe(tr("A", 54.7, 25.3), now + 11, LAND_A + "A")
    assert index.observe(tr("B", 54.70002, 25.3), now + 11, LAND_C + "B") == ["B"]         # held 11 s over 3 reports: merged
    assert index.describe("B") == {"keeper": "A", "source": "mqtt"}


def test_confirm_two_targets_that_only_cross_stay_two(monkeypatch):
    monkeypatch.setitem(LIMITS, "confirm_s", 10.0)
    monkeypatch.setitem(LIMITS, "confirm_n", 3)
    index, now = CrossSourceIndex(True), 1000.0
    for step in range(4):                       # B passes A and is only close for one report
        index.observe(tr("A", 54.7, 25.3), now + step * 5, LAND_A + "A")
        lat = 54.7 + (0.0000 if step == 1 else 0.01 * (step + 1))
        assert index.observe(tr("B", lat, 25.3), now + step * 5, LAND_C + "B") == []


def test_a_third_track_nearby_means_a_formation_and_nothing_merges():
    index, now = CrossSourceIndex(True), 1000.0
    index.observe(tr("A", 54.7, 25.3), now, LAND_A + "A")
    index.observe(tr("C", 54.70005, 25.3), now, LAND_A + "C")                    # a second target of the same source 5 m from A
    assert index.observe(tr("B", 54.70002, 25.3), now, LAND_C + "B") == []


def test_the_kept_marker_says_what_was_merged_into_it():
    import json
    from types import SimpleNamespace
    from protocols.vendors.random.fusion import TwinSuppressions
    layer = TwinSuppressions()
    layer.on_sample(SimpleNamespace(payload=json.dumps({"uid": "B", "keeper": "A", "source": "mqtt"}).encode()))
    assert layer.is_suppressed({"uid": "B"}) and layer.also_reported_by({"uid": "A"}) == ["mqtt"] and layer.also_reported_by({"uid": "Z"}) == []
    from layers.vendors.tak.tak_layer import _build_remarks
    assert "ALSO REPORTED BY: mqtt" in _build_remarks({"uid": "A", "also_reported_by": ["mqtt"]}, "a-f-G-U-C")


def test_corroboration_three_sources_need_half_the_hold_time(monkeypatch):
    monkeypatch.setitem(LIMITS, "confirm_s", 10.0)
    monkeypatch.setitem(LIMITS, "confirm_n", 3)
    index, now = CrossSourceIndex(True), 1000.0
    for t in (0, 3, 6):                                         # three sources agree for 6 s
        index.observe(tr("A", 54.7, 25.3), now + t, LAND_A + "A")
        index.observe(tr("B", 54.70002, 25.3), now + t, LAND_B + "B")
        out = index.observe(tr("C", 54.70001, 25.3), now + t, LAND_C + "C")
    assert sorted(out) == ["B", "C"]                            # two sources would still be waiting for 10 s
    two = CrossSourceIndex(True)
    for t in (0, 3, 6):
        two.observe(tr("A", 54.7, 25.3), now + t, LAND_A + "A")
        out2 = two.observe(tr("B", 54.70002, 25.3), now + t, LAND_B + "B")
    assert out2 == []


def _per_report_us(targets: int) -> float:
    import random
    import time
    rng = random.Random(1)
    index = CrossSourceIndex(True)
    spots = [(rng.uniform(35, 60), rng.uniform(-10, 35), rng.uniform(80, 250), rng.uniform(0, 359)) for _ in range(targets)]
    reports = []
    for i, (lat, lon, spd, hdg) in enumerate(spots):
        reports.append(({"uid": f"A{i}", "lat_deg": lat, "lon_deg": lon, "speed_ms": spd, "heading_deg": hdg}, AIR_A + f"A{i}"))
        reports.append(({"uid": f"B{i}", "lat_deg": lat + 0.0002, "lon_deg": lon + 0.0002, "speed_ms": spd, "heading_deg": hdg}, AIR_B + f"B{i}"))
    rng.shuffle(reports)
    for tr, topic in reports:                                   # first cycle: everything is new
        index.observe(tr, 1000.0, topic)
    start = time.perf_counter()
    for tr, topic in reports:                                   # second cycle: steady state, pairs standing
        index.observe(tr, 1001.0, topic)
    return (time.perf_counter() - start) / len(reports) * 1e6


def test_a_batched_tick_does_not_grow_with_the_number_of_tracks(monkeypatch):
    """Regression (2026-11-20): with the 1 s tick every row of a source was tested against every candidate column of that source, so one
    tick cost rows x columns (minutes at 4,000 targets). Each row must meet only the columns near it."""
    monkeypatch.setitem(LIMITS, "tick_s", 1.0)
    small, large = _per_report_us(500), _per_report_us(4000)
    assert large < small * 4, f"{small:.0f} us at 500 targets, {large:.0f} us at 4000"


def test_cost_per_report_does_not_grow_with_the_number_of_tracks():
    """Regression: the expiry scan ran on every report when the track count was a multiple of 64, and every decision walked every pair; the
    cost per report grew with the track count (1.4 ms at 4,000 targets). It must stay roughly flat: 8x the tracks, well under 4x the cost."""
    small, large = _per_report_us(500), _per_report_us(4000)
    assert large < small * 4, f"{small:.0f} us at 500 targets, {large:.0f} us at 4000"


def test_the_reverse_pair_index_stays_in_step_with_the_pairs():
    index = CrossSourceIndex(True)
    index._pair_set("L1", "K1")
    index._pair_set("L2", "K1")
    assert index._keepers == {"K1": {"L1", "L2"}}
    index._release("L1")
    assert index._keepers == {"K1": {"L2"}} and index._pairs == {"L2": "K1"}
    index._pair_set("L2", "K2")                                  # a loser re-paired moves from one keeper to the other
    assert index._keepers == {"K2": {"L2"}}
    index._release_involving("K2")
    assert index._pairs == {} and index._keepers == {}


def test_two_air_tracks_at_one_place_but_different_heights_are_two_objects():
    index, now = CrossSourceIndex(True), 1000.0
    index.observe(tr("A1", 54.7, 25.3, alt_m=100.0), now, AIR_A + "A1")                    # a hovering drone
    assert index.observe(tr("B1", 54.70002, 25.3, alt_baro_ft=10000), now, AIR_B + "B1") == []   # an airliner right above it (3048 m)


def test_a_track_without_altitude_needs_the_same_motion_near_is_not_enough():
    index, now = CrossSourceIndex(True), 1000.0
    index.observe(tr("A1", 54.7, 25.3, alt_m=100.0), now, AIR_A + "A1")
    assert index.observe(tr("B1", 54.70002, 25.3), now, AIR_B + "B1") == []                # a 2-D radar gives no height, and no motion either
    for speed, heading, merged in ((250.0, 92.0, ["B1"]), (200.0, 92.0, []), (250.0, 115.0, [])):
        index = CrossSourceIndex(True)
        index.observe(tr("A1", 54.7, 25.3, alt_m=9000.0, speed_ms=245.0, heading_deg=90.0), now, AIR_A + "A1")
        assert index.observe(tr("B1", 54.70002, 25.3, speed_ms=speed, heading_deg=heading), now, AIR_B + "B1") == merged, (speed, heading)


def test_altitudes_within_the_gate_agree():
    index, now = CrossSourceIndex(True), 1000.0
    index.observe(tr("A1", 54.7, 25.3, alt_m=100.0), now, AIR_A + "A1")
    assert index.observe(tr("B1", 54.70002, 25.3, alt_baro_ft=450), now, AIR_B + "B1") == ["B1"]   # 137 m: the same target


def test_two_different_identities_at_one_place_are_two_objects():
    for field, a, b in (("mmsi", "244123456", "244999999"), ("callsign", "LOT123", "RYR9ZZ"), ("registration", "SP-LRA", "SP-LRB")):
        index, now = CrossSourceIndex(True), 1000.0
        index.observe(tr("A1", 54.7, 25.3, **{field: a}), now, LAND_A + "A1" if field == "mmsi" else AIR_A + "A1")
        topic = LAND_C + "B1" if field == "mmsi" else AIR_B + "B1"
        assert index.observe(tr("B1", 54.70002, 25.3, **{field: b}), now, topic) == [], field


def test_the_same_identity_written_differently_still_merges():
    index, now = CrossSourceIndex(True), 1000.0
    index.observe(tr("A1", 54.7, 25.3, callsign="LOT 123"), now, AIR_A + "A1")
    assert index.observe(tr("B1", 54.70002, 25.3, callsign="lot-123"), now, AIR_B + "B1") == ["B1"]


def test_a_name_on_only_one_radar_copy_keeps_them_apart():
    index, now = CrossSourceIndex(True), 1000.0
    index.observe(tr("A1", 54.7, 25.3, alt_m=3000.0, callsign="LOT123"), now, AIR_A + "A1")
    assert index.observe(tr("B1", 54.70002, 25.3, alt_m=3000.0), now, AIR_B + "B1") == []      # the unnamed one may be another aircraft


def test_a_parked_track_beside_a_moving_one_is_two_objects_but_equal_speeds_merge():
    index, now = CrossSourceIndex(True), 1000.0
    index.observe(tr("A1", 54.7, 25.3, speed_ms=0.0), now, AIR_A + "A1")                        # hovering
    assert index.observe(tr("B1", 54.70002, 25.3, speed_ms=60.0), now, AIR_B + "B1") == []       # passing right by
    index, now = CrossSourceIndex(True), 1000.0
    index.observe(tr("A1", 54.7, 25.3, speed_ms=60.0, alt_m=300.0), now, AIR_A + "A1")
    assert index.observe(tr("B1", 54.70002, 25.3, speed_ms=62.0, alt_m=310.0), now, AIR_B + "B1") == ["B1"]


def test_the_rank_counts_a_track_that_reports_its_speed():
    assert track_merge._rank({"speed_ms": 30.0}, About()) == 1 and track_merge._rank({}, About()) == 0


def test_a_released_copy_is_announced_so_the_layer_draws_it_at_once():
    import json
    from types import SimpleNamespace
    from protocols.vendors.random.fusion import TwinSuppressions
    index, now = CrossSourceIndex(True), 1000.0
    index.observe(tr("A", 54.7, 25.3), now, LAND_A + "A")
    assert index.observe(tr("B", 54.70002, 25.3), now, LAND_C + "B") == ["B"]
    index.observe(tr("A2", 54.70004, 25.3), now + 1, LAND_A + "A2")               # now ambiguous: B is released
    index.observe(tr("B", 54.70002, 25.3), now + 2, LAND_C + "B")
    assert index.drain_released() == [("B", {"keeper": "A", "source": "mqtt"})] and index.drain_released() == []
    layer = TwinSuppressions()
    layer.on_sample(SimpleNamespace(payload=json.dumps({"uid": "B", "keeper": "A", "source": "mqtt"}).encode()))
    assert layer.is_suppressed({"uid": "B"})
    layer.on_sample(SimpleNamespace(payload=json.dumps({"uid": "B", "release": True, "keeper": "A", "source": "mqtt"}).encode()))
    assert not layer.is_suppressed({"uid": "B"}) and layer.also_reported_by({"uid": "A"}) == []


def test_the_kept_marker_is_drawn_at_the_combined_position():
    import json
    from types import SimpleNamespace
    from protocols.vendors.random.fusion import TwinSuppressions
    index, now = CrossSourceIndex(True), 1000.0
    index.observe(tr("A", 54.7, 25.3, ce_m=30.0, alt_m=900.0), now, AIR_A + "A")
    assert index.observe(tr("B", 54.7, 25.3006, ce_m=30.0, alt_m=900.0), now, AIR_B + "B") == ["B"]     # 39 m east, equal errors
    fused = index.fused("B")
    assert 0.0002 < fused["fused_dlon"] < 0.0004 and abs(fused["fused_dlat"]) < 1e-6 and fused["fused_ce_m"] < 30.0
    layer = TwinSuppressions()
    layer.on_sample(SimpleNamespace(payload=json.dumps({"uid": "B", "keeper": "A", "source": "sapient", **fused}).encode()))
    moved = layer.fused_position({"uid": "A", "lat_deg": 54.7, "lon_deg": 25.3})
    assert abs(moved["lon_deg"] - (25.3 + fused["fused_dlon"])) < 1e-9 and moved["position_ce_m"] == fused["fused_ce_m"]
    assert layer.fused_position({"uid": "Z", "lat_deg": 1, "lon_deg": 1}) is None
    from layers.vendors.tak.tak_layer import _build_remarks
    assert "position combined" in _build_remarks({"uid": "A", "also_reported_by": ["sapient"], "position_ce_m": 21.2}, "a-u-A")


def test_a_stated_95_percent_radius_becomes_a_one_sigma_error():
    assert abs(track_merge._ce_of({"position_accuracy_m": 30}) - 30 / 2.4477) < 1e-9
    assert track_merge._ce_of({"ce_m": 12}, 5.0) == 12.0 and track_merge._ce_of({}, 5.0) == 5.0 and track_merge._ce_of({}) is None


def test_a_plausible_track_time_is_used_and_a_wild_one_is_not():
    assert track_merge._report_time({"_ts": 995.0}, 1000.0) == 995.0
    assert track_merge._report_time({"_ts": 10.0}, 1000.0) == 1000.0 and track_merge._report_time({"_ts": True}, 1000.0) == 1000.0


def test_a_peer_copy_is_never_joined_by_position():
    index, now = CrossSourceIndex(True), 1000.0
    index.observe(tr("U1", 54.7, 25.3), now, LAND_C + "U1")
    assert index.observe(tr("peer-xx-demo-F1", 54.70003, 25.3, peer="xx-demo"), now, LAND_A + "peer-xx-demo-F1") == []


def _peer_beside_ours(peer_icao):
    """Our ICAO-keyed aircraft and a peer's (tagged: its address is `peer_icao24`) 190 m apart on one course, for 12 s."""
    index, said = CrossSourceIndex(True), []
    for i in range(12):
        now, lon = 1000.0 + i, 25.3 + i * 0.0015
        index.observe({"uid": "aaaaaa", "icao24": "aaaaaa", "lat_deg": 54.7, "lon_deg": lon, "speed_ms": 96, "heading_deg": 90}, now, AIR_A + "aaaaaa")
        said = index.observe(tr("peer-xx-demo-1", 54.7017, lon, speed_ms=96, heading_deg=90, peer="xx-demo", peer_icao24=peer_icao), now, AIR_B + "p1")
    return said


def test_a_peers_other_aircraft_is_never_merged_away_but_its_copy_of_ours_is():
    assert _peer_beside_ours("bbbbbb") == []                         # a formation: two addresses are two aircraft
    assert _peer_beside_ours("AAAAAA") == ["peer-xx-demo-1"]         # the same aircraft: one marker, ours
