"""The mesh block the gateway hands every edge router, built from the Edge routers list and the NetBird peers."""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "compose" / "zenoh-admin"))

from api import fleet_mesh  # noqa: E402

PEERS = {"100.64.0.1": "a-edge.example.org", "100.64.0.2": "B-EDGE"}


def test_every_edge_is_listed_with_its_netbird_address_and_key():
    mesh = fleet_mesh.build_mesh(["XX/UNIT/B-EDGE", "XX/UNIT/A-EDGE", "XX/UNIT/C-EDGE"], PEERS, "gateway1")
    assert mesh["peers"] == [{"name": "A-EDGE", "endpoint": "tls/100.64.0.1:7447"}, {"name": "B-EDGE", "endpoint": "tls/100.64.0.2:7447"},
                             {"name": "C-EDGE", "endpoint": ""}]                      # C is not a NetBird peer we see: it dials, nobody dials it
    assert mesh["keys"] == ["XX/UNIT/A-EDGE/**", "XX/UNIT/B-EDGE/**", "XX/UNIT/C-EDGE/**"] and mesh["upstream"] == ["gateway1"] and mesh["gateways"] == []


def test_one_edge_has_nothing_to_mesh_with():
    assert fleet_mesh.build_mesh(["XX/UNIT/A-EDGE"], PEERS, "gateway1") is None
    assert fleet_mesh.build_mesh([], PEERS, "gateway1") is None


def test_digest_changes_with_the_mesh_and_is_empty_without_one():
    one = fleet_mesh.build_mesh(["x/A-EDGE", "x/B-EDGE"], PEERS, "gw")
    two = fleet_mesh.build_mesh(["x/A-EDGE", "x/B-EDGE", "x/C-EDGE"], PEERS, "gw")
    assert fleet_mesh.digest(one) and fleet_mesh.digest(one) != fleet_mesh.digest(two) and fleet_mesh.digest(None) == ""


def test_with_several_gateways_every_edge_gets_every_gateway_even_a_lone_edge():
    members = [{"name": "gw-a", "url": "https://gw-a.example.org:1414"}, {"name": "gw-b", "url": "https://10.0.0.2"}]
    mesh = fleet_mesh.build_mesh(["XX/UNIT/A-EDGE"], PEERS, "gw-a", members)
    assert mesh["gateways"] == ["tls/gw-a.example.org:7447", "tls/10.0.0.2:7447"] and mesh["upstream"] == ["gw-a", "gw-b"]
    assert fleet_mesh.build_mesh([], PEERS, "gw-a", members) is None


def test_an_edge_is_told_to_dial_the_routers_the_gateway_dials_as_well():
    mesh = fleet_mesh.build_mesh(["XX/UNIT/A-EDGE"], PEERS, "gw-a", [], ["tls/zenoh1.nb.example.org:7448", "tcp/127.0.0.1:1", "tls/zenoh1.nb.example.org:7448"])
    assert mesh["gateways"] == ["tls/zenoh1.nb.example.org:7448"]
    assert "tcp/127.0.0.1:1" not in mesh["gateways"]                  # never a plaintext or loopback endpoint
    assert fleet_mesh.build_mesh(["XX/UNIT/A-EDGE"], PEERS, "gw-a", [], []) is None
