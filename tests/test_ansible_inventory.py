"""The control node's inventory generator: edge and -inter peers from `netbird status --json`, nothing else."""

import importlib.util
import pathlib

ROOT = pathlib.Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location("efdi_inventory", ROOT / "ansible/roles/control_node/files/efdi-inventory.py")
inv = importlib.util.module_from_spec(spec)
spec.loader.exec_module(inv)

STATUS = {"peers": {"details": [
    {"fqdn": "SITE-A-01-edge.example.org", "netbirdIp": "100.127.1.1", "status": "Connected"},
    {"fqdn": "site-b-02-edge.example.org", "netbirdIp": "100.127.1.2", "status": "Connecting"},
    {"fqdn": "relay-inter.example.org", "netbirdIp": "100.127.2.1", "status": "Connected"},
    {"fqdn": "tak.example.org", "netbirdIp": "100.127.6.10", "status": "Connected"},
    {"fqdn": "no-address-edge.example.org", "status": "Connected"},
]}}


def test_only_edge_and_inter_peers_become_hosts_with_their_netbird_address():
    groups = inv.build(STATUS)["all"]["children"]
    assert set(groups["edges"]["hosts"]) == {"SITE-A-01-edge", "site-b-02-edge"}
    assert groups["edges"]["hosts"]["SITE-A-01-edge"] == {"ansible_host": "100.127.1.1", "efdi_connected": True}
    assert groups["inter"]["hosts"] == {"relay-inter": {"ansible_host": "100.127.2.1", "efdi_connected": True}}


def test_a_peer_that_is_not_connected_is_listed_as_such_or_left_out_on_request():
    assert inv.build(STATUS)["all"]["children"]["edges"]["hosts"]["site-b-02-edge"]["efdi_connected"] is False
    only = inv.build(STATUS, connected_only=True)["all"]["children"]["edges"]["hosts"]
    assert set(only) == {"SITE-A-01-edge"}


def test_the_yaml_is_plain_and_an_empty_fleet_gives_an_empty_inventory():
    text = inv.dump_yaml(inv.build(STATUS))
    assert "ansible_host: \"100.127.1.1\"" in text and "efdi_connected: true" in text and "efdi_connected: false" in text
    assert inv.build({"peers": {"details": []}}) == {"all": {"children": {}}}
