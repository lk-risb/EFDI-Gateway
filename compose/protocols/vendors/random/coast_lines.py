"""Coastline lines for a country that the land borders leave open.

A country's own outline (geoBoundaries ADM0) is a closed ring: its coast and its land borders together. The land borders are drawn from
OpenStreetMap as one line per border (osm_borders.py), so drawing the whole ring would draw them twice, from two sources that never agree on
the exact line. `coast_lines` keeps only the stretches of the ring that are farther than `clip_m` from every land border line, so what is left
is the coast (an island's whole ring when it touches no land border), with each end moved onto the nearest land border point so the lines meet.

Pure: no network, no files. Data (c) geoBoundaries, see region_geometry.py.
"""

import math

from protocols.vendors.random.geo_simplify import _douglas_peucker

CLIP_M = 4000.0              # a ring point this close to a land border line belongs to the land border
STEP_M = 1000.0              # rings and masks are densified to this spacing before they are compared (a straight stretch has few points)
SIMPLIFY_DEG = 0.0008        # about 90 m
CHUNK_VERTICES = 450         # same cut as the land lines: a TAK line is sent out and back as a ring and its CoT event must stay under 65,000 bytes
_CELL = 0.1


def _metres(a, b) -> float:
    return math.hypot((b[0] - a[0]) * 111320.0 * math.cos(math.radians((a[1] + b[1]) / 2)), (b[1] - a[1]) * 110540.0)


def _dense(points: list, step: float = STEP_M) -> list:
    out = []
    for a, b in zip(points, points[1:]):
        out.append(a)
        parts = int(_metres(a, b) // step)
        for k in range(1, parts + 1):
            f = k / (parts + 1)
            out.append([a[0] + (b[0] - a[0]) * f, a[1] + (b[1] - a[1]) * f])
    if points:
        out.append(points[-1])
    return out


def mask(lines: list) -> dict:
    """A grid of the points of the land border lines (densified), for the nearness test."""
    grid = {}
    for line in lines:
        for p in _dense(line):
            grid.setdefault((int(p[0] // _CELL), int(p[1] // _CELL)), []).append(p)
    return grid


def _near(grid: dict, p, clip_m: float) -> bool:
    cx, cy = int(p[0] // _CELL), int(p[1] // _CELL)
    for dx in (-2, -1, 0, 1, 2):
        for dy in (-1, 0, 1):
            for q in grid.get((cx + dx, cy + dy), ()):
                if _metres(p, q) <= clip_m:
                    return True
    return False


def _nearest(grid: dict, p, clip_m: float):
    """The land border point nearest to `p` within about clip_m, else `p`: a coast line ends ON the border so the two meet."""
    cx, cy = int(p[0] // _CELL), int(p[1] // _CELL)
    best, best_d = p, clip_m * 1.5
    for dx in (-2, -1, 0, 1, 2):
        for dy in (-1, 0, 1):
            for q in grid.get((cx + dx, cy + dy), ()):
                d = _metres(p, q)
                if d < best_d:
                    best, best_d = q, d
    return best


def _cut(line: list, eps: float, chunk: int) -> list:
    if len(line) > 2:
        line = [line[i] for i in _douglas_peucker(line, eps)]
    return [line[s:s + chunk] for s in range(0, len(line) - 1, chunk - 1) if len(line[s:s + chunk]) >= 2]


def coast_lines(rings: list, grid: dict, clip_m: float = CLIP_M, eps: float = SIMPLIFY_DEG, chunk: int = CHUNK_VERTICES) -> list:
    """[[lon, lat], ...] lines: the part of each ring that is not a land border (`grid` from mask()), simplified and cut into pieces."""
    out = []
    for ring in rings:
        pts = _dense(ring[:-1] + [ring[0]] if ring and ring[0] != ring[-1] else ring)[:-1]
        if len(pts) < 3:
            continue
        land = [_near(grid, p, clip_m) for p in pts]
        if not any(land):
            out.extend(_cut(pts + [pts[0]], eps, chunk))             # an island, or a coast with no land border: the whole ring
            continue
        if all(land):
            continue
        start = land.index(True)
        order = list(range(start, len(pts))) + list(range(start))
        run = []
        for index in order + [order[0]]:
            if not land[index]:
                if not run:
                    run.append(pts[index - 1])                         # the last land point: the line meets the border
                run.append(pts[index])
            elif run:
                run.append(pts[index])
                run[0], run[-1] = _nearest(grid, run[0], clip_m), _nearest(grid, run[-1], clip_m)
                out.extend(_cut(run, eps, chunk))
                run = []
    return out


def ring_area(ring: list) -> float:
    return abs(sum(a[0] * b[1] - b[0] * a[1] for a, b in zip(ring, ring[1:]))) / 2


def pick_rings(rings: list, bbox=(24.0, -170.0, 70.0, 45.0), min_area: float = 0.02, limit: int = 60) -> list:
    """The largest rings whose centre lies in `bbox` (south, west, north, east): this keeps the mainland, the big islands and Alaska,
    and drops Greenland, Svalbard, the Arctic islands and the overseas territories."""
    south, west, north, east = bbox
    chosen = []
    for ring in rings:
        if len(ring) < 4 or ring_area(ring) < min_area:
            continue
        lon = sum(p[0] for p in ring) / len(ring)
        lat = sum(p[1] for p in ring) / len(ring)
        if south <= lat <= north and west <= lon <= east:
            chosen.append(ring)
    return sorted(chosen, key=ring_area, reverse=True)[:limit]
