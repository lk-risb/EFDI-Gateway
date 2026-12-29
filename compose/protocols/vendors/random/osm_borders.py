"""Country borders from OpenStreetMap, one line per border.

geoBoundaries publishes one outline per country, each digitised at its own level of detail (Belarus's "full" file has
484 vertices, Lithuania's 51,000), so two neighbours never draw the same line twice alike. OpenStreetMap keeps a border
once: the way between Lithuania and Belarus belongs to both country relations. This module reads those relations'
land boundary ways (admin_level 2, never the maritime limit of a territorial sea) from the Overpass API, keeps a copy under
${POD_STATE_DIR}/region-geometry (refreshed after 30 days; an old copy is used when the download fails) and hands back
lines coloured by the countries each way separates: red when either side is an aggressor state, blue otherwise.

Data (c) OpenStreetMap contributors, ODbL 1.0, https://www.openstreetmap.org/copyright
"""

import json
import math
import os
import time
import urllib.error
import urllib.parse
import urllib.request

from protocols.vendors.random.geo_simplify import _douglas_peucker

ENDPOINTS = ("https://overpass-api.de/api/interpreter", "https://overpass.kumi.systems/api/interpreter",
             "https://overpass.private.coffee/api/interpreter")
CACHE_TTL_S = 30 * 86400
DATA_VERSION = 5             # 5: land ways plus maritime bridges (lagoons, river mouths) and 2 km stubs, so the line reaches the coast and never runs out to sea; older copies only fill in while a download runs
MAX_BYTES = 64 * 1024 * 1024
CREDIT = "Borders: OpenStreetMap contributors (ODbL 1.0) https://www.openstreetmap.org/copyright"
_HEADERS = {"User-Agent": "EFDI-osm-borders (open data, credit OpenStreetMap contributors)"}
# Countries whose relations are read (the theatre and the neighbours that share a border with it), and the area of
# the ways kept: south, west, north, east.
# NATO (2026): blue lines everywhere they are, the USA and Canada included; the aggressor states and their neighbours stay in the list.
NATO = ("AL", "BE", "BG", "CA", "HR", "CZ", "DK", "EE", "FI", "FR", "DE", "GR", "HU", "IS", "IT", "LV", "LT", "LU", "ME", "NL", "MK", "NO",
        "PL", "PT", "RO", "SK", "SI", "ES", "SE", "TR", "GB", "US")
COUNTRIES = tuple(dict.fromkeys(NATO + ("UA", "BY", "RU", "MD")))
BBOX = (24.0, -170.0, 72.0, 45.0)   # south, west, north, east: the NATO area from Alaska to Turkey (no overseas territories, no Pacific)
BRIDGE_M = 25000             # a chain of maritime ways of at most this length that joins two land ends is kept: a border that crosses a lagoon or a river mouth
STUB_M = 5000                # a maritime way within this distance of ONE land end is kept: the last stretch to the coast; a way that runs out to sea is not
SIMPLIFY_DEG = 0.00012       # about 13 m: a border along a river keeps its bends, a straight one loses its dense points
CHUNK_VERTICES = 450         # a line is cut here: TAK draws it out and back as a ring, so its CoT event stays under 65,000 bytes


def query() -> str:
    codes = "|".join(COUNTRIES)
    return ('[out:json][timeout:240];\n'
            'rel["boundary"="administrative"]["admin_level"="2"]["ISO3166-1"~"^({})$"]->.c;\n'
            '.c out body;\n'
            '(way(r.c)({box})["maritime"!="yes"];way(r.c)({box})["maritime"="yes"](if:length()<{tail}););\n'
            'out tags geom;\n').format(codes, box="{},{},{},{}".format(*BBOX), tail=BRIDGE_M)


def _read(endpoint: str, body: str, timeout: int = 280) -> bytes:
    request = urllib.request.Request(endpoint, data=urllib.parse.urlencode({"data": body}).encode(), headers=_HEADERS)
    with urllib.request.urlopen(request, timeout=timeout) as resp:
        data = resp.read(MAX_BYTES + 1)
    if len(data) > MAX_BYTES:
        raise ValueError("response over {} bytes".format(MAX_BYTES))
    return data


def _digest(raw: dict) -> dict | None:
    """{"relations": {ISO code: [way ids]}, "ways": {way id: [[lon, lat], ...]}} from an Overpass answer, or None."""
    elements = raw.get("elements") if isinstance(raw, dict) else None
    if not isinstance(elements, list):
        return None
    if "runtime error" in str(raw.get("remark", "")).lower():
        return None                  # Overpass answers a timed-out or out-of-memory query with HTTP 200 and the part it had: never keep that
    relations, ways, sea = {}, {}, []
    for element in elements:
        if not isinstance(element, dict):
            continue
        if element.get("type") == "relation":
            code = (element.get("tags") or {}).get("ISO3166-1")
            if code:
                relations[code] = [m["ref"] for m in element.get("members", []) if m.get("type") == "way"]
        elif element.get("type") == "way" and isinstance(element.get("geometry"), list):
            points = [[round(p["lon"], 6), round(p["lat"], 6)] for p in element["geometry"] if "lon" in p and "lat" in p]
            if len(points) >= 2:
                ways[str(element["id"])] = points
                if (element.get("tags") or {}).get("maritime") == "yes":
                    sea.append(str(element["id"]))
    if not relations or not ways or not _complete({"relations": relations}):
        return None
    return {"v": DATA_VERSION, "relations": {code: [str(i) for i in ids] for code, ids in relations.items()}, "ways": ways, "sea": sea}


def _cache_path(cache_dir: str | None = None) -> str:
    return os.path.join(cache_dir or os.path.join(os.environ.get("POD_STATE_DIR") or "/tmp", "region-geometry"), "osm-borders.json")


def _complete(data: dict) -> bool:
    """Every country asked for has its relation: a copy cut short by a server (a country missing) is not kept or trusted."""
    return all(code in (data.get("relations") or {}) for code in COUNTRIES)


def _plausible(data) -> bool:
    """Shape check of a copy on disk: relations map a code to a list of way ids, every way is a list of [lon, lat] pairs."""
    if not (isinstance(data, dict) and isinstance(data.get("relations"), dict) and isinstance(data.get("ways"), dict)
            and data["relations"] and data["ways"]):
        return False
    if not all(isinstance(ids, list) for ids in data["relations"].values()):
        return False
    for points in data["ways"].values():
        if not (isinstance(points, list) and len(points) >= 2):
            return False
        for point in (points[0], points[-1]):
            if not (isinstance(point, list) and len(point) == 2 and all(isinstance(c, (int, float)) for c in point)):
                return False
    return isinstance(data.get("sea", []), list)


def cached(cache_dir: str | None = None) -> dict | None:
    """The copy on disk whatever its age or version (None when there is none or its shape is wrong): drawn while a fresh download runs, so the
    per-country outlines (coast and all) are never the first picture."""
    try:
        with open(_cache_path(cache_dir), encoding="utf-8") as handle:
            data = json.load(handle)
    except (OSError, ValueError):
        return None
    return data if _plausible(data) else None


def cache_is_fresh(cache_dir: str | None = None, now: float | None = None) -> bool:
    """True when the copy on disk is of the current data version and under 30 days old: what `load` returns without downloading."""
    data = cached(cache_dir)
    try:
        age = (time.time() if now is None else now) - os.path.getmtime(_cache_path(cache_dir))
    except OSError:
        return False
    return bool(data) and data.get("v") == DATA_VERSION and age < CACHE_TTL_S and _complete(data)


def load(cache_dir: str | None = None, now: float | None = None, read=_read, endpoints=ENDPOINTS) -> dict | None:
    """The border data, from the cache when it is under 30 days old, otherwise downloaded; an old copy when the download fails, None when
    there is neither."""
    now = time.time() if now is None else now
    path = _cache_path(cache_dir)
    cache_dir = os.path.dirname(path)
    cached = None
    try:
        with open(path, encoding="utf-8") as handle:
            cached = json.load(handle)
        if (isinstance(cached, dict) and cached.get("ways") and cached.get("v") == DATA_VERSION and _complete(cached)
                and now - os.path.getmtime(path) < CACHE_TTL_S):
            return cached
    except (OSError, ValueError):
        cached = None
    body = query()
    for endpoint in endpoints:
        try:
            data = _digest(json.loads(read(endpoint, body)))
        except (urllib.error.URLError, OSError, ValueError, KeyError, TypeError):
            continue
        if data:
            try:
                os.makedirs(cache_dir, exist_ok=True)
                temporary = path + ".tmp"
                with open(temporary, "w", encoding="utf-8") as handle:
                    json.dump(data, handle, separators=(",", ":"))
                os.replace(temporary, path)
            except OSError:
                pass
            return data
    return cached if isinstance(cached, dict) and cached.get("ways") else None


def _stitch(ways: list) -> list:
    """Ways (lists of [lon, lat]) joined end to end into longer lines wherever one ends exactly where another starts."""
    pending = [list(w) for w in ways]
    ends = {}
    for index, way in enumerate(pending):
        ends.setdefault(tuple(way[0]), []).append(index)
        ends.setdefault(tuple(way[-1]), []).append(index)
    used, lines = set(), []
    for start in range(len(pending)):
        if start in used:
            continue
        used.add(start)
        line = list(pending[start])
        for grow_front in (False, True):
            while True:
                tip = tuple(line[0] if grow_front else line[-1])
                nxt = next((i for i in ends.get(tip, []) if i not in used), None)
                if nxt is None:
                    break
                used.add(nxt)
                piece = list(pending[nxt])
                if grow_front:
                    piece = piece if tuple(piece[-1]) == tip else piece[::-1]
                    line = piece[:-1] + line
                else:
                    piece = piece if tuple(piece[0]) == tip else piece[::-1]
                    line = line + piece[1:]
        lines.append(line)
    return lines


def _metres(points: list) -> float:
    total = 0.0
    for (lon1, lat1), (lon2, lat2) in zip(points, points[1:]):
        total += math.hypot((lon2 - lon1) * 111320.0 * math.cos(math.radians((lat1 + lat2) / 2)), (lat2 - lat1) * 110540.0)
    return total


def _sea_to_drop(data: dict) -> set:
    """The maritime ways to LEAVE OUT. Two kinds are kept: a BRIDGE (a chain of maritime ways of at most BRIDGE_M that joins two different land
    ends: a border crossing a lagoon or a river mouth, however many ways it is cut into) and a short STUB (at most STUB_M from one land end: the
    last stretch to the coast). A way that leaves a land end and runs out to sea (Narva Bay, the sea limit of a territorial sea) fits neither, so
    the line ends at the coast. Known limit: without a coastline the first STUB_M of a sea limit that leaves a land end is kept too."""
    ways = data.get("ways") or {}
    sea = [w for w in (data.get("sea") or []) if w in ways]
    if not sea:
        return set()
    seaset = set(sea)
    reach = {}                                    # node -> {land end: metres from it}, only within BRIDGE_M
    for way_id, points in ways.items():
        if way_id not in seaset:
            for end in (tuple(points[0]), tuple(points[-1])):
                reach.setdefault(end, {})[end] = 0.0
    length = {w: _metres(ways[w]) for w in sea}
    ends = {w: (tuple(ways[w][0]), tuple(ways[w][-1])) for w in sea}
    changed = True
    while changed:
        changed = False
        for w in sea:
            for here, there in (ends[w], ends[w][::-1]):
                for source, dist in list(reach.get(here, {}).items()):
                    d = dist + length[w]
                    if d <= BRIDGE_M and d < reach.setdefault(there, {}).get(source, math.inf):
                        reach[there][source] = d
                        changed = True
    kept = set()
    for w in sea:
        a, b = ends[w]
        ra, rb = reach.get(a, {}), reach.get(b, {})
        bridge = any(sa != sb and da + length[w] + db <= BRIDGE_M for sa, da in ra.items() for sb, db in rb.items())
        stub = bool(ra or rb) and min(list(ra.values()) + list(rb.values())) + length[w] <= STUB_M
        if bridge or stub:
            kept.add(w)
    return seaset - kept


def lines(data: dict, colours: dict, eps: float = SIMPLIFY_DEG, chunk: int = CHUNK_VERTICES) -> list:
    """[(colour, [[lon, lat], ...]), ...]: each way coloured by the countries whose relations hold it (`colours` maps
    an ISO code to "red" or "blue"; red wins on a shared way, a way held by no listed country is left out), joined
    into longer lines per colour, thinned by Douglas-Peucker and cut into pieces of at most `chunk` vertices (a piece
    shares its last point with the next one). Blue lines come first, red last."""
    owners = {}
    for code, ids in (data.get("relations") or {}).items():
        for way_id in ids:
            owners.setdefault(str(way_id), set()).add(code)
    grouped = {"blue": [], "red": []}
    drop = _sea_to_drop(data)
    for way_id, points in (data.get("ways") or {}).items():
        if way_id in drop:
            continue
        held = [colours[c] for c in owners.get(way_id, ()) if c in colours]
        if held:
            grouped["red" if "red" in held else "blue"].append(points)
    out = []
    for colour in ("blue", "red"):
        for line in _stitch(grouped[colour]):
            if len(line) > 2:
                line = [line[i] for i in _douglas_peucker(line, eps)]
            for start in range(0, len(line) - 1, chunk - 1):
                piece = line[start:start + chunk]
                if len(piece) >= 2:
                    out.append((colour, piece))
    return out
