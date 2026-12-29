"""Every point track that a translator or bridge publishes goes out in all three views (SAPIENT, JSON, protobuf);
areas and lines stay JSON because SAPIENT cannot carry them."""

import pathlib
import sys

import pytest

ROOT = pathlib.Path(__file__).resolve().parents[1]
for sub in ("compose", "compose/protocols/vendors/random", "compose/generated", "compose/generated/protocols", "compose/control",
            "compose/bridges/vendors/mapa", "compose/bridges/vendors/deepstate", "compose/bridges/vendors/geoconfirmed",
            "compose/bridges/vendors/dronestrikemap"):
    sys.path.insert(0, str(ROOT / sub))

from protocols.vendors.random import generic_json, geojson, mqtt_json  # noqa: E402
from protocols.vendors.random.gateway import publish_dual  # noqa: E402
from protocols.vendors.random.proto.normalized_track_pb2 import NormalizedTrack  # noqa: E402

PREFIX = "EFDI/gateway1/land/ingest/unknown/unit"


class Session:
    def __init__(self):
        self.keys = []

    def put(self, key, payload, **_):
        self.keys.append(key)


def _views(session):
    return sorted(k.rsplit("/", 3)[-3] if k.endswith("/sapient/tracks/v1") or k.endswith("/proto/tracks/v1") else "json"
                  for k in session.keys)


@pytest.mark.parametrize("record", [
    geojson.normalize({"type": "Feature", "geometry": {"type": "Point", "coordinates": [25.3, 54.7]}, "properties": {"id": "a"}}, "x")[0],
    generic_json.normalize({"id": "x1", "lat": 54.7, "lon": 25.3, "type": "drone"}, "EFDI/gateway1/raw/json/x"),
    mqtt_json.normalize({"id": "dev1", "lat": 54.7, "lon": 25.3}, "fleet/dev1"),
])
def test_a_translator_record_has_all_three_views(record):
    record = record[0] if isinstance(record, tuple) else record
    assert record
    session = Session()
    publish_dual(session, PREFIX, dict(record), NormalizedTrack)
    assert _views(session) == ["json", "proto", "sapient"]


def test_a_bridge_point_goes_out_in_every_view_and_an_area_stays_json():
    import dronestrikemap_bridge
    import geoconfirmed_bridge
    import mapa_bridge
    import deepstate_bridge
    point = {"uid": "P-1", "lat_deg": 54.7, "lon_deg": 25.3, "type": "event", "_ts": 1.0, "_src": "t"}
    area = {"uid": "Z-1", "lat_deg": 54.7, "lon_deg": 25.3, "type": "zone", "_ts": 1.0, "_src": "t",
            "geometry": {"type": "Polygon", "coordinates": [[[25, 54], [26, 54], [26, 55], [25, 54]]]}}
    for module in (mapa_bridge, deepstate_bridge, geoconfirmed_bridge, dronestrikemap_bridge):
        on_point, on_area = Session(), Session()
        module._put(on_point, PREFIX, point)
        module._put(on_area, PREFIX, area)
        assert _views(on_point) == ["json", "proto", "sapient"], module.__name__
        assert _views(on_area) == ["json"], module.__name__
