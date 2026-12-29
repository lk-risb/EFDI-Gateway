"""The two consumers of an edge router's raw datagrams: CoT to TAK, NVG into the SitaWare feed."""

import pathlib
import sys
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import pytest

ROOT = pathlib.Path(__file__).resolve().parents[1]
for sub in ("compose", "compose/control", "compose/generated", "compose/generated/protocols"):
    sys.path.insert(0, str(ROOT / sub))

from bridges.vendors.tak import tak_bridge  # noqa: E402
from layers.vendors.sitaware import sitaware_layer  # noqa: E402
from bridges.vendors.sitaware import sitaware_bridge  # noqa: E402
from protocols.vendors.random import edge_raw  # noqa: E402
from protocols.vendors.random.proto.raw_envelope_pb2 import RawEnvelope  # noqa: E402

ROOT_TOPIC = "XX/UNIT/SITE-A-EDGE"


def sample(payload: bytes, protocol: str = "unknown"):
    envelope = RawEnvelope(source="udp-ingress", protocol=protocol, payload=payload, transport="udp")
    return SimpleNamespace(payload=envelope.SerializeToString())


def cot() -> bytes:
    now = datetime.now(timezone.utc)
    stamp = lambda delta: (now + delta).strftime("%Y-%m-%dT%H:%M:%SZ")  # noqa: E731
    return ('<event version="2.0" uid="ADSB-1" type="a-u-A" time="{}" start="{}" stale="{}" how="m-g">'
            '<point lat="54.7" lon="25.3" hae="100" ce="9" le="9"/><detail/></event>'.format(
                stamp(timedelta()), stamp(timedelta()), stamp(timedelta(minutes=1)))).encode()


class FakeSender:
    def __init__(self):
        self.sent = []

    def send(self, xml: str) -> None:
        self.sent.append(xml)


def handler(rate: float = 100.0):
    sender, counters = FakeSender(), tak_bridge.EdgeCounters()
    return sender, counters, tak_bridge.make_edge_handler(ROOT_TOPIC, sender, edge_raw.TokenBucket(rate), counters, verbose=False)


def test_cot_from_an_edge_router_reaches_tak_byte_for_byte_and_untagged():
    sender, counters, on_sample = handler()
    original = cot()
    on_sample(sample(original))
    assert counters.forwarded == 1 and len(sender.sent) == 1
    assert sender.sent[0] == original and isinstance(sender.sent[0], bytes)          # the exact bytes the sensor sent
    assert ROOT_TOPIC.encode() not in sender.sent[0] and b"efdi_edge" not in sender.sent[0]       # the origin is not written into the event


def test_other_payloads_are_ignored_and_invalid_cot_is_counted_not_forwarded():
    sender, counters, on_sample = handler()
    on_sample(sample(bytes([48, 0, 5, 1, 2]), "asterix"))
    on_sample(sample(b"hello"))
    on_sample(SimpleNamespace(payload=b"not a protobuf envelope \xff\xff"))
    assert sender.sent == [] and counters.refused == 0
    on_sample(sample(cot().replace(b'lat="54.7"', b'lat="999"')))
    assert sender.sent == [] and counters.refused == 1


def test_a_flood_is_rate_limited():
    sender, counters, on_sample = handler(rate=2.0)
    for _ in range(10):
        on_sample(sample(cot()))
    assert counters.forwarded == 2 and counters.rate_limited == 8


def test_raw_nvg_from_an_edge_router_enters_the_feed_and_refreshes_in_place():
    cache = sitaware_layer.NVGFeedCache(stale_s=60, max_tracks=10)
    on_sample = sitaware_bridge._make_edge_nvg_handler(ROOT_TOPIC, cache, SimpleNamespace(stale_s=60, verbose=False))
    document = b'<nvg version="2.0.2"><point uri="p1" symbol="app6d:SFGPUCI----D---" x="25.3" y="54.7"/></nvg>'
    on_sample(sample(document))
    on_sample(sample(document))                      # the same item again replaces itself
    body, count = cache.document()
    assert count == 1 and b'uri="p1"' in body
    on_sample(sample(b"<nvg><!DOCTYPE x></nvg>"))    # refused, the feed is unchanged
    assert cache.document()[1] == 1


ODD_NVG = (b'\xef\xbb\xbf<?xml version="1.0" encoding="UTF-8"?>\n<!-- from the sensor -->\n<nvg version="2.0.1" xmlns="https://tide.act.nato.int/schemas/2012/10/nvg">\n'
           b"  <point uri='p1' symbol='app6d:SFGPUCI----D---' x='25.3' y='54.7'/>\n  <circle cx='1' cy='2' r='3'/>\n</nvg>\n")


def test_an_edge_nvg_document_is_kept_exactly_as_sent_and_its_items_still_enter_the_merged_feed():
    cache = sitaware_layer.NVGFeedCache(stale_s=60, max_tracks=10)
    on_sample = sitaware_bridge._make_edge_nvg_handler(ROOT_TOPIC, cache, SimpleNamespace(stale_s=60, verbose=False))
    on_sample(sample(ODD_NVG))
    name = edge_raw.feed_name(ROOT_TOPIC)
    assert cache.raw_names() == [name] and cache.raw_document(name) == ODD_NVG        # byte for byte: BOM, declaration, comment, whitespace, quotes, version
    assert cache.document()[1] == 2                                                   # the merged feed still gets both items
    newer = ODD_NVG.replace(b"x='25.3'", b"x='25.4'")
    on_sample(sample(newer))
    assert cache.raw_document(name) == newer                                          # the next document replaces the whole previous one
    on_sample(sample(b"<nvg><!DOCTYPE x></nvg>"))
    on_sample(sample(b"<nvg/>"))
    assert cache.raw_document(name) == newer                                          # refused documents change nothing


def test_edge_nvg_documents_expire_and_two_edges_with_one_last_name_do_not_overwrite_each_other():
    clock = [0.0]
    cache = sitaware_layer.NVGFeedCache(stale_s=10, max_tracks=10, clock=lambda: clock[0])
    first = cache.set_raw("XX/UNIT/A/S1-EDGE", b"<nvg><point/></nvg>")
    second = cache.set_raw("XY/XX/B/S1-EDGE", b"<nvg><circle/></nvg>")
    assert first == "S1-EDGE" and second != first and second.startswith("S1-EDGE-")
    assert cache.raw_document(first) == b"<nvg><point/></nvg>" and cache.raw_document(second) == b"<nvg><circle/></nvg>"
    assert cache.set_raw("XX/UNIT/A/S1-EDGE", b"<nvg><square/></nvg>") == first          # the same edge keeps its name
    clock[0] = 11.0
    assert cache.raw_document(first) is None and cache.raw_names() == []


def test_check_nvg_returns_the_same_bytes_and_feed_names_are_plain():
    assert edge_raw.check_nvg(ODD_NVG) is ODD_NVG
    assert edge_raw.feed_name("XX/UNIT/SITE-A-EDGE") == "SITE-A-EDGE" and edge_raw.feed_name("a/b c/../x y") == "x-y" and edge_raw.feed_name("///") == "edge"
    with pytest.raises(edge_raw.EdgeRawError):
        edge_raw.check_nvg(b'<!DOCTYPE nvg []><nvg><point/></nvg>')



def test_a_cot_target_that_went_to_tak_raw_is_not_drawn_a_second_time_as_a_track():
    """An edge router that translates its own CoT sends the frame and the track. TAK took the frame byte for byte: the track would be a second marker."""
    import json
    import time
    sender, _, on_raw = handler()
    on_track = tak_bridge.make_handler("a-u-A", sender, verbose=False)

    def track(uid: str, **extra):
        fields = {"uid": uid, "cot_type": "a-u-A", "lat_deg": 54.7, "lon_deg": 25.3, "_ts": time.time(), "_src": "cot", **extra}
        return SimpleNamespace(payload=json.dumps(fields).encode(), key_expr="XX/UNIT/gateway1/air/cot/unknown/aircraft/tracks/v1")

    on_raw(sample(cot()))                                   # uid ADSB-1
    on_track(track("ADSB-1"))
    assert len(sender.sent) == 1
    on_track(track("ADSB-2"))                               # no raw copy of this one: drawn
    assert len(sender.sent) == 2
    other = track("ADSB-1", cot_type=None, lat_deg=55.0)    # the same id from a source that is not CoT: drawn
    on_track(other)
    assert len(sender.sent) == 3
