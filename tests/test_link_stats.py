"""Per-link byte counters: the `ss -tin` parser of the control agent and the rates the topology derives from two looks."""

import os
import pathlib
import sys

ROOT = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "compose" / "control"))
sys.path.insert(0, str(ROOT / "compose" / "zenoh-admin"))
os.environ.setdefault("ZENOH_ADMIN_DB_USER", "test")
os.environ.setdefault("ZENOH_ADMIN_DB_PASSWORD", "test")
os.environ.setdefault("ZENOH_ADMIN_SECRET_KEY", "test-secret")
os.environ.setdefault("PARTNER_NAMESPACE", "hq")

import link_stats  # noqa: E402

SS = """0      0           192.0.2.5:7447     100.64.10.4:41234
\t cubic wscale:7,7 rto:204 rtt:3.5/1.2 mss:1348 cwnd:10 bytes_sent:123456 bytes_retrans:0 bytes_acked:123456 bytes_received:98765 segs_out:300
0      0        [::ffff:192.0.2.5]:51000 [::ffff:100.127.9.1]:7448
\t cubic bytes_sent:10 bytes_acked:10 bytes_received:20
0      0           192.0.2.5:7447     100.64.10.5:5555
\t cubic wscale:7,7 rtt:1/1
"""


def test_ss_output_becomes_links_with_the_kernels_byte_counters():
    links = link_stats.parse(SS)
    assert links[0] == {"local": ["192.0.2.5", 7447], "remote": ["100.64.10.4", 41234], "bytes_sent": 123456, "bytes_received": 98765}
    assert links[1]["local"] == ["192.0.2.5", 51000] and links[1]["remote"] == ["100.127.9.1", 7448] and (links[1]["bytes_sent"], links[1]["bytes_received"]) == (10, 20)
    assert links[2]["bytes_sent"] == 0 and links[2]["bytes_received"] == 0           # a socket the kernel reports no counters for is zero, not missing
    assert link_stats.parse("") == [] and link_stats.parse("garbage line\n") == []


def test_missing_ss_is_reported_as_unavailable_not_as_zero_traffic(monkeypatch):
    def boom(*a, **k):
        raise OSError("no ss")
    monkeypatch.setattr(link_stats.subprocess, "run", boom)
    assert link_stats.read() == {"ok": True, "available": False, "links": []}
    assert link_stats.read(()) == {"ok": True, "available": False, "links": []}


def test_rates_come_from_two_looks_and_a_replaced_connection_restarts():
    from api.topology import link_rates
    link = lambda s, r: [{"remote": ["100.64.10.4", 41234], "bytes_sent": s, "bytes_received": r}]      # noqa: E731
    prev: dict = {}
    first = link_rates(link(1000, 500), 100.0, prev)[("100.64.10.4", 41234)]
    assert first == {"sent": 1000, "received": 500, "sent_per_s": None, "received_per_s": None}        # no rate from one look
    second = link_rates(link(3000, 1500), 110.0, prev)[("100.64.10.4", 41234)]
    assert second["sent_per_s"] == 200 and second["received_per_s"] == 100
    assert link_rates(link(3100, 1500), 110.4, prev)[("100.64.10.4", 41234)]["sent_per_s"] is None   # two looks under a second apart give no rate; the baseline stays
    assert link_rates(link(3400, 1500), 111.0, prev)[("100.64.10.4", 41234)]["sent_per_s"] == 400    # 400 bytes since the baseline at 110.0, one second ago
    replaced = link_rates(link(50, 10), 120.0, prev)[("100.64.10.4", 41234)]
    assert replaced["sent_per_s"] is None and replaced["sent"] == 50                                   # counter went down: a new connection
    assert link_rates([], 130.0, prev) == {} and prev == {}                                              # a link that is gone is forgotten
