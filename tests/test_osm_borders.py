"""Country borders from OpenStreetMap: one line per border, coloured by the countries it separates."""
import json
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "compose"))

from protocols.vendors.random import osm_borders  # noqa: E402

# LT-BY border (way 1, 2 joined end to end), LT-LV border (way 3), BY-RU border (way 4), an outside border PL-DE (way 5)
DATA = {
    "relations": {"LT": ["1", "2", "3"], "BY": ["1", "2", "4"], "LV": ["3"], "RU": ["4"], "PL": ["5"], "DE": ["5"]},
    "ways": {
        "1": [[24.0, 54.0], [24.1, 54.1], [24.2, 54.2]],
        "2": [[24.2, 54.2], [24.3, 54.3]],
        "3": [[22.0, 56.0], [22.5, 56.2]],
        "4": [[27.0, 55.0], [27.5, 55.5]],
        "5": [[15.0, 52.0], [15.1, 52.1]],
    },
}
COLOURS = {"LT": "blue", "LV": "blue", "PL": "blue", "BY": "red", "RU": "red"}


def test_a_shared_border_is_one_red_line_and_blue_lines_come_first():
    out = osm_borders.lines(DATA, COLOURS)
    assert [c for c, _ in out] == ["blue", "blue", "red", "red"]
    red = [line for colour, line in out if colour == "red"]
    assert [[24.0, 54.0], [24.3, 54.3]] in [[l[0], l[-1]] for l in red] or [[24.3, 54.3], [24.0, 54.0]] in [[l[0], l[-1]] for l in red]


def test_ways_of_unlisted_countries_are_left_out_and_chunks_overlap_by_one_point():
    data = {"relations": {"XX": ["1"]}, "ways": {"1": [[0.0, 0.0], [1.0, 1.0]]}}
    assert osm_borders.lines(data, COLOURS) == []
    long_line = {"relations": {"LT": ["1"]}, "ways": {"1": [[20.0 + i * 0.01, 54.0 + (i % 2) * 0.01] for i in range(30)]}}
    pieces = osm_borders.lines(long_line, COLOURS, eps=0.0, chunk=10)
    assert all(len(piece) <= 10 for _, piece in pieces) and len(pieces) >= 3
    assert pieces[0][1][-1] == pieces[1][1][0]


def test_load_downloads_once_then_uses_the_cache_and_falls_back_to_an_old_copy(tmp_path, monkeypatch):
    monkeypatch.setattr(osm_borders, "COUNTRIES", ("LT",))      # these tests use a one-country answer
    answer = {"elements": [
        {"type": "relation", "id": 9, "tags": {"ISO3166-1": "LT"}, "members": [{"type": "way", "ref": 1}]},
        {"type": "way", "id": 1, "geometry": [{"lat": 54.0, "lon": 24.0}, {"lat": 54.1, "lon": 24.1}]}]}
    calls = []

    def read(endpoint, body):
        calls.append(endpoint)
        return json.dumps(answer).encode()

    first = osm_borders.load(str(tmp_path), now=1000.0, read=read)
    assert first["relations"] == {"LT": ["1"]} and first["ways"]["1"][0] == [24.0, 54.0]
    osm_borders.load(str(tmp_path), now=2000.0, read=read)
    assert len(calls) == 1                                                       # fresh cache: no second download

    def broken(endpoint, body):
        raise OSError("down")

    old = osm_borders.load(str(tmp_path), now=1000.0 + 40 * 86400, read=broken, endpoints=("a", "b"))
    assert old == first                                                          # stale copy beats nothing
    assert osm_borders.load(str(tmp_path / "empty"), now=1.0, read=broken, endpoints=("a",)) is None


def test_the_query_names_the_countries_and_drops_the_maritime_limit():
    text = osm_borders.query()
    assert "LT" in text and '["maritime"!="yes"]' in text and "out tags geom" in text      # land ways plus only SHORT maritime ways (a lagoon crossing), never the territorial sea limit
    assert 'if:length()<' in text and "US" in text


def test_a_copy_from_before_the_land_only_query_is_only_a_fallback(tmp_path, monkeypatch):
    monkeypatch.setattr(osm_borders, "COUNTRIES", ("LT",))      # these tests use a one-country answer
    old = {"relations": {"LT": ["1"]}, "ways": {"1": [[21.0, 55.0], [21.1, 55.1]]}}            # an older copy: it may hold sea limits
    (tmp_path / "osm-borders.json").write_text(json.dumps(old))
    fresh = {"elements": [{"type": "relation", "tags": {"ISO3166-1": "LT"}, "members": [{"type": "way", "ref": 2}]},
                          {"type": "way", "id": 2, "geometry": [{"lon": 20.0, "lat": 55.5}, {"lon": 20.1, "lat": 55.6}]}]}
    got = osm_borders.load(str(tmp_path), read=lambda e, b, timeout=0: json.dumps(fresh).encode(), endpoints=("a",))
    assert got["v"] == osm_borders.DATA_VERSION and "2" in got["ways"]
    dead = osm_borders.load(str(tmp_path / "x"), read=lambda *a, **k: (_ for _ in ()).throw(OSError()), endpoints=("a",))
    assert dead is None


def test_a_short_maritime_way_joined_to_land_is_kept_and_a_sea_limit_is_not():
    # land way 1 ends at a lagoon; maritime way 2 crosses it (about 5 km) to land way 3; maritime way 4 (about 40 km) is the sea limit that leaves from the same coast
    data = {
        "relations": {"PL": ["1", "2", "3", "4"], "RU": ["1", "2", "3", "4"]},
        "ways": {
            "1": [[19.0, 54.45], [19.6, 54.45]],
            "2": [[19.6, 54.45], [19.65, 54.45]],
            "3": [[19.65, 54.45], [19.8, 54.45]],
            "4": [[19.0, 54.45], [19.0, 54.8]],
        },
        "sea": ["2", "4"],
    }
    out = osm_borders.lines(data, {"PL": "blue", "RU": "red"})
    covered = {tuple(p) for _, line in out for p in line}
    assert any(line[0] == [19.0, 54.45] and line[-1] == [19.8, 54.45] for _, line in out)   # one line runs through the lagoon crossing to the far land way
    assert (19.0, 54.8) not in covered                                      # the long sea limit stays out


def test_an_old_version_cache_is_replaced_and_still_drawn_when_the_download_fails(tmp_path, monkeypatch):
    monkeypatch.setattr(osm_borders, "COUNTRIES", ("LT",))      # these tests use a one-country answer
    old = {"v": 3, "relations": {"LT": ["1"]}, "ways": {"1": [[24.0, 54.0], [24.1, 54.1], [24.2, 54.2]]}}      # a version 3 copy: no "sea" list
    (tmp_path / "osm-borders.json").write_text(json.dumps(old))
    answer = {"elements": [
        {"type": "relation", "id": 9, "tags": {"ISO3166-1": "LT"}, "members": [{"type": "way", "ref": 2}]},
        {"type": "way", "id": 2, "tags": {"maritime": "yes"}, "geometry": [{"lat": 54.0, "lon": 24.0}, {"lat": 54.1, "lon": 24.1}]}]}
    fresh = osm_borders.load(str(tmp_path), read=lambda e, b: json.dumps(answer).encode())
    assert fresh["v"] == osm_borders.DATA_VERSION and fresh["sea"] == ["2"]          # the fresh copy under 30 days old is NOT trusted: its version is old
    def broken(endpoint, body):
        raise OSError("down")
    (tmp_path / "osm-borders.json").write_text(json.dumps(old))
    fallback = osm_borders.load(str(tmp_path), read=broken, endpoints=("a",))
    assert fallback["v"] == 3 and osm_borders.lines(fallback, COLOURS)               # old data is drawn rather than nothing


def test_a_way_that_runs_out_to_sea_from_one_land_end_is_not_a_bridge_and_a_short_stub_is():
    # land way 1 ends at a river mouth; maritime way 2 (about 1 km) reaches the coast, maritime way 3 (about 16 km) runs out into the bay
    data = {
        "relations": {"EE": ["1", "2", "3"], "RU": ["1", "2", "3"]},
        "ways": {
            "1": [[28.0, 59.3], [28.04, 59.47]],
            "2": [[28.04, 59.47], [28.05, 59.475]],
            "3": [[28.05, 59.475], [27.8, 59.55]],
        },
        "sea": ["2", "3"],
    }
    out = osm_borders.lines(data, {"EE": "blue", "RU": "red"})
    covered = {tuple(p) for _, line in out for p in line}
    assert (28.05, 59.475) in covered and (27.8, 59.55) not in covered


def test_a_bridge_cut_into_several_ways_keeps_every_way_wherever_the_middle_node_lies():
    # land end A, maritime ways of 7 km and 11 km (the middle node M is nearer A), land end B: one 18 km lagoon crossing in two ways
    data = {
        "relations": {"LT": ["1", "2", "3", "4"], "RU": ["1", "2", "3", "4"]},
        "ways": {
            "1": [[19.0, 54.45], [19.2, 54.45]],
            "2": [[19.2, 54.45], [19.3, 54.45]],      # about 6.5 km
            "3": [[19.3, 54.45], [19.48, 54.45]],     # about 11.7 km
            "4": [[19.48, 54.45], [19.7, 54.45]],
        },
        "sea": ["2", "3"],
    }
    assert osm_borders._sea_to_drop(data) == set()
    out = osm_borders.lines(data, {"LT": "blue", "RU": "red"})
    assert any(line[0] == [19.0, 54.45] and line[-1] == [19.7, 54.45] for _, line in out)


def test_a_chain_longer_than_a_bridge_and_longer_than_a_stub_is_dropped():
    data = {
        "relations": {"LT": ["1", "2"], "RU": ["1", "2"]},
        "ways": {"1": [[19.0, 54.45], [19.2, 54.45]], "2": [[19.2, 54.45], [19.2, 54.9]]},      # the second way is about 50 km
        "sea": ["2"],
    }
    assert osm_borders._sea_to_drop(data) == {"2"}


def test_cached_ignores_a_malformed_copy(tmp_path):
    (tmp_path / "osm-borders.json").write_text(json.dumps({"ways": ["x"], "relations": {"LT": []}}))
    assert osm_borders.cached(str(tmp_path)) is None
    (tmp_path / "osm-borders.json").write_text("not json")
    assert osm_borders.cached(str(tmp_path)) is None


def test_cached_checks_the_shape_deeply_and_cache_is_fresh_needs_version_and_age(tmp_path, monkeypatch):
    monkeypatch.setattr(osm_borders, "COUNTRIES", ("LT",))      # these tests use a one-country answer
    (tmp_path / "osm-borders.json").write_text(json.dumps({"relations": {"LT": 5}, "ways": {"1": "x"}}))
    assert osm_borders.cached(str(tmp_path)) is None
    good = {"v": osm_borders.DATA_VERSION, "relations": {"LT": ["1"]}, "ways": {"1": [[24.0, 54.0], [24.1, 54.1]]}, "sea": []}
    (tmp_path / "osm-borders.json").write_text(json.dumps(good))
    assert osm_borders.cached(str(tmp_path)) == good
    mtime = os.path.getmtime(tmp_path / "osm-borders.json")
    assert osm_borders.cache_is_fresh(str(tmp_path), now=mtime + 86400)
    assert not osm_borders.cache_is_fresh(str(tmp_path), now=mtime + 40 * 86400)
    (tmp_path / "osm-borders.json").write_text(json.dumps(dict(good, v=3)))
    assert not osm_borders.cache_is_fresh(str(tmp_path), now=mtime + 1)


def _answer(codes, remark=None):
    out = {"elements": [{"type": "relation", "id": i, "tags": {"ISO3166-1": c}, "members": [{"type": "way", "ref": 1}]} for i, c in enumerate(codes)]
           + [{"type": "way", "id": 1, "geometry": [{"lat": 54.0, "lon": 24.0}, {"lat": 54.1, "lon": 24.1}]}]}
    if remark:
        out["remark"] = remark
    return out


def test_a_cut_short_overpass_answer_is_never_kept(tmp_path):
    whole = _answer(osm_borders.COUNTRIES)
    assert osm_borders._digest(whole)
    assert osm_borders._digest(_answer(osm_borders.COUNTRIES, "runtime error: Query timed out in \"query\" at line 3 after 241 seconds.")) is None
    assert osm_borders._digest(_answer([c for c in osm_borders.COUNTRIES if c != "PL"])) is None            # Poland missing: cut short


def test_an_incomplete_copy_on_disk_is_downloaded_again_even_when_it_is_new(tmp_path):
    partial = _answer([c for c in osm_borders.COUNTRIES if c != "PL"])
    short = {"v": osm_borders.DATA_VERSION, "relations": {c: ["1"] for c in osm_borders.COUNTRIES if c != "PL"}, "ways": {"1": [[24.0, 54.0], [24.1, 54.1]]}, "sea": []}
    (tmp_path / "osm-borders.json").write_text(json.dumps(short))
    assert not osm_borders.cache_is_fresh(str(tmp_path))
    calls = []
    fresh = osm_borders.load(str(tmp_path), read=lambda e, b: calls.append(e) or json.dumps(_answer(osm_borders.COUNTRIES)).encode())
    assert calls and "PL" in fresh["relations"]
