#!/usr/bin/env python3
"""Score the cross-source merge (track_merge.CrossSourceIndex over correlate.Correlator) on USAREUR-AF/goat-processors' correlate benchmark.

The benchmark (Apache-2.0) is not copied here: clone it anywhere and generate its scenarios once,
    git clone https://github.com/USAREUR-AF/goat-processors && (cd goat-processors && python3 -I tools/bench/bench.py generate)
then run, with the dev venv:
    compose/zenoh-admin/.venv/bin/python tools/fusion-bench.py <goat-processors checkout> [FUSION_X=value ...]

Each scenario's reports are fed to CrossSourceIndex.observe() in arrival order (now = the report's time) and scored by the benchmark's own
score.py. Two pictures are scored:
  c2  - what the C2s show: each kept copy, moved to the combined position, holding the copies announced as merged into it; every other
        copy on its own. This is the number that matters.
  raw - the correlator's system tracks, before the confirmation hold and the ambiguity rule.
Settings are environment variables, so pass them on the command line (FUSION_MERGE_CONFIRM_S=5 ...).
Measured 2026-11-20, 50 random scenarios: before (fixed 100 m gate) F1 0.29, 7 false merges; now c2 F1 0.83. Their best pack scores 0.961.
"""
import json
import os
import sys

if len(sys.argv) < 2:
    sys.exit(__doc__)
GOAT = os.path.abspath(sys.argv[1])
for kv in sys.argv[2:]:
    k, _, v = kv.partition("=")
    os.environ[k] = v
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path[:0] = [os.path.join(ROOT, "transformer"), os.path.join(ROOT, "transformer", "control"), os.path.join(ROOT, "compose"), os.path.join(ROOT, "compose", "control"), os.path.join(GOAT, "tools", "bench")]
from translator.fusion import track_merge  # noqa: E402
import bench  # noqa: E402  (goat-processors/tools/bench)
import score as scoring  # noqa: E402


class EverySource(track_merge.CrossSourceIndex):
    """Score the merge itself: on the gateway only two radars may be joined by position."""
    def radar_of(self, _track, about):
        return about.source



def run(vector):
    idx = EverySource(track_merge.Settings.from_env())
    corr = idx._corr
    c2, raw = {}, {}
    for step in vector["steps"]:
        if "ingest" in step:
            r = step["ingest"]
            dim = "air" if str(r.get("type", "")).startswith("a-u-A") else "sea"
            key = "%s/%s" % (r["track.source_id"], r["uid"])
            tr = {"uid": key, "lat_deg": r["lat"], "lon_deg": r["lon"]}
            for a, b in (("ce", "ce_m"), ("speed_ms", "speed_ms"), ("course", "heading_deg"), ("hae", "alt_m")):
                if a in r:
                    tr[b] = r[a]
            idx.observe(tr, r["time_ms"] / 1000.0, track_merge.About(source=str(r["track.source_id"]), dimension=dim))
            continue
        now_ms = step["tick"]
        now = now_ms / 1000.0
        out, shown = [], set()
        for keeper, losers in sorted(idx._keepers.items()):
            if keeper not in corr.entities:
                continue
            lat, lon = corr.position(keeper, now)
            f = idx.fused(sorted(losers)[0])
            out.append({"system": "k:" + keeper, "members": sorted({keeper} | losers),
                        "lat": lat + f.get("fused_dlat", 0.0), "lon": lon + f.get("fused_dlon", 0.0)})
            shown |= {keeper} | losers
        for key, e in sorted(corr.entities.items()):
            if key not in shown:
                a = e.attrs
                lat, lon = track_merge._extrapolate_pos(a["lat"], a["lon"], a["speed"], a["heading"], now - a["t"])
                out.append({"system": key, "members": [key], "lat": lat, "lon": lon})
        c2[now_ms] = out
        raw[now_ms] = [{"system": n, "members": sorted(m), **{k: corr.estimate(n, now)[k] for k in ("lat", "lon")}}
                       for n, m in corr.systems.items()]
    return {"c2": c2, "raw": raw}


def main():
    scen = os.path.join(GOAT, "build", "bench", "scenarios")
    if not os.path.isdir(scen):
        sys.exit("no scenarios in %s: run `python3 -I tools/bench/bench.py generate` in the goat-processors checkout first" % scen)
    totals = {v: {} for v in ("c2", "raw")}
    for vector, truth in bench.load_scenarios(scen):
        family = bench.OWN_SET.get(truth["family"], "named")
        for view, ticks in run(vector).items():
            s = scoring.score(truth, vector, ticks)
            totals[view][family] = s if family not in totals[view] else scoring.add(totals[view][family], s)
    for view, sets in totals.items():
        for family in ("named", "random", "time"):
            if family in sets:
                d = scoring.derive(sets[family])
                print("%-4s %-7s F1 %.3f  precision %.3f  recall %.3f  false merges %3d  missed merges %3d  swaps %3d  GOSPA %4.0f m" % (
                    view, family, d["f1"], d["precision"], d["recall"], d["false_merges"], d["missed_merges"], d["swaps"], d["gospa_m"]))
    print(json.dumps({"settings": {k: v for k, v in os.environ.items() if k.startswith("FUSION_")}}))


if __name__ == "__main__":
    main()
