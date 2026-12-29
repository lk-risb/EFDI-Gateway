"""Made-up traffic and latency for the local dev preview only (scripts/dev.sh up), so the Live traffic panels have something to draw.

Started only when the rehearsal fleet is on (EFDI_FLEET_MOCK, which the dev preview sets and a real gateway never does). It feeds the same recorders the real
observer feeds; names start with "demo". It never touches Zenoh and never runs in production.
"""

from __future__ import annotations

import asyncio
import json
import random
import time

from . import flow, latency

ROOT = "demo/efdi/gateway"
FEEDS = [  # (feed, messages per second, typical bytes, fabric ms, source age s)
    (ROOT + "/air/096-231/radar", 45, 640, 12, 1.4),
    (ROOT + "/air/trackfusion/fused", 30, 520, 4, 0.0),
    (ROOT + "/land/mainline_dronuradaras/acoustic", 3, 380, 9, 0.0),
    (ROOT + "/raw/tak/cot", 20, 900, 15, 0.0),
    ("demo/edge/EDGE-A/raw/asterix", 55, 410, 85, 0.0),
]


async def run() -> None:
    while True:
        now = time.time()
        for feed, per_s, size, fabric_ms, source_s in FEEDS:
            for _ in range(max(1, int(per_s * 0.5))):
                nbytes = max(40, int(random.gauss(size, size * 0.15)))
                flow.record("{}/x{}/tracks/v1".format(feed, random.randint(1, 6)), nbytes, "application/json", None, now)
                latency.record("fabric:" + feed, max(0.0, random.gauss(fabric_ms, fabric_ms * 0.25)) / 1000, now)
                latency.record("decode:" + feed, max(0.0, random.gauss(0.004, 0.002)), now)
                if source_s:
                    latency.record("source:" + feed, max(0.0, random.gauss(source_s, 0.3)), now)
        latency.record("edge-cmd:EDGE-A", max(0.05, random.gauss(0.32, 0.08)), now)
        latency.remote("demo/_meta/latency/tak_layer", json.dumps({"input-age": {"n": 400, "p50_ms": 6, "p95_ms": 18, "p99_ms": 30, "max_ms": 52, "min_ms": 1},
                                                                    "handle": {"n": 400, "p50_ms": 3, "p95_ms": 9, "p99_ms": 15, "max_ms": 33, "min_ms": 1}}).encode(), now)
        latency.remote("demo/_meta/latency/sitaware_layer", json.dumps({"feed-item-age-median": {"n": 30, "p50_ms": 4800, "p95_ms": 5200, "p99_ms": 5400, "max_ms": 5400, "min_ms": 2100},
                                                                         "fetch-interval": {"n": 30, "p50_ms": 10000, "p95_ms": 10020, "p99_ms": 10100, "max_ms": 10100, "min_ms": 9990}}).encode(), now)
        await asyncio.sleep(0.5)
