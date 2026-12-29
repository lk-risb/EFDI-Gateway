"""Coast lines: the part of a country outline that is not a land border."""
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "compose"))

from protocols.vendors.random import coast_lines  # noqa: E402

SQUARE = [[10.0, 50.0], [11.0, 50.0], [11.0, 51.0], [10.0, 51.0], [10.0, 50.0]]


def test_an_island_with_no_land_border_is_kept_whole():
    out = coast_lines.coast_lines([SQUARE], coast_lines.mask([]))
    assert out and out[0][0] == out[0][-1]                          # one closed line, the whole ring


def test_the_stretch_that_is_a_land_border_is_cut_out_and_the_coast_meets_it():
    border = [[11.0, 50.0], [11.0, 51.0]]                           # the east side is a land border drawn from another source
    out = coast_lines.coast_lines([SQUARE], coast_lines.mask([border]))
    xs = [p[0] for line in out for p in line]
    assert out and min(xs) == 10.0
    middle_of_the_border = [p for line in out for p in line if p[0] == 11.0 and 50.2 < p[1] < 50.8]
    assert middle_of_the_border == []                               # no point on the land border itself
    ends = [(line[0], line[-1]) for line in out]
    assert any(abs(a[0] - 11.0) < 0.001 or abs(b[0] - 11.0) < 0.001 for a, b in ends)    # a line ends ON the border


def test_a_ring_that_is_all_land_border_gives_nothing():
    border = [list(p) for p in SQUARE]
    assert coast_lines.coast_lines([SQUARE], coast_lines.mask([border])) == []


def test_pick_rings_keeps_the_mainland_and_drops_far_and_tiny_rings():
    big = [[0.0, 40.0], [5.0, 40.0], [5.0, 45.0], [0.0, 45.0], [0.0, 40.0]]
    tiny = [[0.0, 40.0], [0.01, 40.0], [0.01, 40.01], [0.0, 40.0]]
    greenland = [[-50.0, 70.0], [-30.0, 70.0], [-30.0, 83.0], [-50.0, 83.0], [-50.0, 70.0]]
    assert coast_lines.pick_rings([tiny, greenland, big]) == [big]


def test_long_lines_are_cut_into_pieces_that_share_a_point():
    ring = [[10.0 + i * 0.01, 50.0 + (i % 2) * 0.01] for i in range(1000)]
    ring += [[ring[0][0], ring[0][1] - 1.0], ring[0]]
    out = coast_lines.coast_lines([ring], coast_lines.mask([]), eps=0.0, chunk=100)
    assert all(len(line) <= 100 for line in out) and len(out) > 5 and out[0][-1] == out[1][0]
