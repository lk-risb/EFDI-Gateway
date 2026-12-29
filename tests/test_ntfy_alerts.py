"""ntfy alerts: URL safety, edge-triggered sending, edge presence, and delivery to a (fake) ntfy server."""

import http.server
import pathlib
import sys
import threading

import pytest

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1] / "compose" / "control"))
import ntfy_alerts as na  # noqa: E402


@pytest.mark.parametrize("url", ["", "ftp://x/y", "https://", "https://user:pw@ntfy.example.org", "http://ntfy.example.org", "https://ntfy.sh", "https://x.ntfy.sh/"])
def test_unsafe_addresses_are_refused(url):
    with pytest.raises(ValueError):
        na.validate_url(url)


def test_safe_addresses_pass_and_overrides_work():
    assert na.validate_url("https://ntfy.example.org/") == "https://ntfy.example.org"
    assert na.validate_url("http://100.64.0.5:8080", allow_http=True) == "http://100.64.0.5:8080"
    assert na.validate_url("https://ntfy.sh", allow_public=True) == "https://ntfy.sh"


def test_an_alert_is_sent_once_reminded_later_and_resolved():
    sent, now = [], [1000.0]
    alerts = na.Alerts(lambda *a: sent.append(a[0]), remind_s=100, clock=lambda: now[0])
    alerts.update("k", True, "Disk", "full")
    alerts.update("k", True, "Disk", "full")                 # same alert: not sent again
    now[0] += 150
    alerts.update("k", True, "Disk", "full")                 # reminder
    alerts.update("k", False, "Disk", "ok")                  # clears
    alerts.update("k", False, "Disk", "ok")                  # nothing more
    assert sent == ["Disk", "Disk", "Resolved: Disk"]


def test_a_failed_send_is_retried_not_lost():
    calls = []
    def flaky(*a):
        calls.append(1)
        if len(calls) == 1:
            raise OSError("down")
    alerts = na.Alerts(flaky)
    alerts.update("k", True, "t", "b")
    alerts.update("k", True, "t", "b")
    assert len(calls) == 2


def test_edge_presence_goes_silent_only_after_the_grace_time():
    now = [0.0]
    p = na.EdgePresence(clock=lambda: now[0])
    p.token("XX/UNIT/EDGE1/_meta/alive/presence", True)
    p.token("XX/UNIT/EDGE1/_meta/alive/edge-udp-ingress", True)
    p.token("XX/UNIT/EDGE1/_meta/alive/presence", False)
    assert p.silent(300) == {}                                # one token left
    p.token("XX/UNIT/EDGE1/_meta/alive/edge-udp-ingress", False)
    now[0] = 299
    assert p.silent(300) == {}
    now[0] = 301
    assert list(p.silent(300)) == ["XX/UNIT/EDGE1"] and p.silent(300, own="XX/UNIT/EDGE1") == {}
    p.token("XX/UNIT/EDGE1/_meta/alive/presence", True)        # back
    assert p.silent(300) == {}


def test_delivery_to_a_fake_ntfy_server_carries_the_token_and_the_message():
    seen = {}

    class Handler(http.server.BaseHTTPRequestHandler):
        def do_POST(self):
            seen.update(path=self.path, auth=self.headers.get("Authorization"), title=self.headers.get("Title"),
                        body=self.rfile.read(int(self.headers["Content-Length"])).decode())
            self.send_response(200); self.end_headers(); self.wfile.write(b"{}")
        def log_message(self, *a): pass

    server = http.server.HTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    na.send("http://127.0.0.1:{}".format(server.server_port), "EFDI", "tk_secret", "Edge router silent: XX/UNIT/EDGE1", "No sign of life", "high", "rotating_light")
    server.shutdown()
    assert seen == {"path": "/EFDI", "auth": "Bearer tk_secret", "title": "Edge router silent: XX/UNIT/EDGE1", "body": "No sign of life"}


def test_delivery_failures_are_counted_and_reset_on_success():
    ok = [False]
    def sender(*a):
        if not ok[0]:
            raise OSError("down")
    alerts = na.Alerts(sender, remind_s=1)
    alerts.update("k", True, "x", "y"); alerts.update("k", True, "x", "y")
    assert alerts.status()["consecutive_failures"] == 2 and alerts.status()["last_error"] == "OSError"
    ok[0] = True
    alerts.update("k", True, "x", "y")
    assert alerts.status()["consecutive_failures"] == 0 and alerts.status()["last_ok"] is not None


def test_many_silent_edges_make_a_few_messages_and_one_summary():
    sent = []
    alerts = na.Alerts(lambda title, *a: sent.append(title))
    presence = na.EdgePresence(clock=lambda: 1000.0)
    for i in range(40):
        presence._gone_since["XX/UNIT/e%02d-edge" % i] = 0.0
    na.run_checks(alerts, presence, own="", grace_s=60, signer_path="", signer_days=10, disk_pct=101, disk_paths=())
    na.run_checks(alerts, presence, own="", grace_s=60, signer_path="", signer_days=10, disk_pct=101, disk_paths=())
    assert len(sent) == na.MAX_EDGE_ALERTS + 1, sent
    assert any("35 more edge routers silent" in t for t in sent)


def test_listed_edge_routers_not_heard_for_days_raise_one_alert(tmp_path):
    path = tmp_path / "fleet-alerts.json"
    path.write_text('{"stale_edges": ["xx/sp/b-edge"], "days": 14, "at": 1}')
    assert na.stale_edges(str(path)) == (["xx/sp/b-edge"], 14)
    assert na.stale_edges(str(tmp_path / "missing.json")) == ([], 0)
    sent = []
    alerts = na.Alerts(lambda *a: sent.append(a[0]))
    na.run_checks(alerts, na.EdgePresence(), own="", grace_s=300, signer_path="", signer_days=10, disk_pct=101, disk_paths=(),
                  fleet_path=str(path))
    assert any("not heard for 14 days" in title for title in sent)


def test_fleet_records_that_do_not_match_raise_one_report_only_alert(tmp_path):
    path = tmp_path / "fleet-alerts.json"
    path.write_text('{"stale_edges": [], "days": 14, "reconcile": ["b-edge is revoked but still a NetBird peer: delete it in the NetBird dashboard"]}')
    sent = []
    alerts = na.Alerts(lambda *a: sent.append(a[:2]))
    na.run_checks(alerts, na.EdgePresence(), own="", grace_s=300, signer_path="", signer_days=10, disk_pct=101, disk_paths=(), fleet_path=str(path))
    assert [t for t, _ in sent] == ["1 fleet records do not match"]
    assert "b-edge is revoked" in sent[0][1] and "nothing was changed" in sent[0][1]
    assert na.reconcile_findings(str(tmp_path / "missing.json")) == []


def test_a_problem_of_the_gateway_itself_raises_an_alert(tmp_path):
    path = tmp_path / "fleet-alerts.json"
    path.write_text('{"problems": ["This gateway could not take over all shared settings: config: rolled_back"]}')
    sent = []
    alerts = na.Alerts(lambda *a: sent.append(a[:2]))
    na.run_checks(alerts, na.EdgePresence(), own="", grace_s=300, signer_path="", signer_days=10, disk_pct=101, disk_paths=(), fleet_path=str(path))
    assert [t for t, _ in sent] == ["The gateway needs attention"] and "config: rolled_back" in sent[0][1]


def test_the_gateways_own_services_never_count_as_a_silent_edge_router(monkeypatch):
    """presence.py announces them under the data root; compared with the bare name, a restart of this gateway would report itself."""
    monkeypatch.delenv("DATA_NAMESPACE_PREFIX", raising=False)
    monkeypatch.setenv("NAMESPACE_PREFIX", "xx/org")
    monkeypatch.setenv("PARTNER_NAMESPACE", "gateway1")
    now = [0.0]
    seen = na.EdgePresence(clock=lambda: now[0])
    for key in ("xx/org/gateway1/_meta/alive/tak_layer", "xx/sp/a-edge/_meta/alive/edge-control"):
        seen.token(key, True)
        seen.token(key, False)
    now[0] = 1000.0
    assert list(seen.silent(300, own=na.own_namespace())) == ["xx/sp/a-edge"]


def test_only_a_router_on_the_list_is_missed(tmp_path, monkeypatch):
    """Every edge announces itself, also one that nobody approved and one that was removed. Another gateway is not on this list and is missed as before."""
    sent = []
    alerts, presence = na.Alerts(lambda title, *a: sent.append(title)), na.EdgePresence(clock=lambda: 1000.0)
    presence._gone_since.update({"xx/org/inter1/a-edge": 0.0, "xx/org/inter1/b-edge": 0.0, "xx/org/gateway2": 0.0})
    monkeypatch.setenv("POD_STATE_DIR", str(tmp_path))
    (tmp_path / "zenoh").mkdir()

    def check():
        sent.clear()
        na.run_checks(alerts, presence, own="", grace_s=60, signer_path="", signer_days=10, disk_pct=101, disk_paths=())
        return sorted(title.replace("Edge router silent: ", "") for title in sent)

    (tmp_path / "zenoh" / "edge-roots").write_text("xx/org/inter1/a-edge\n")
    assert check() == ["xx/org/gateway2", "xx/org/inter1/a-edge"]
    (tmp_path / "zenoh" / "edge-roots").write_text("")
    assert check() == ["Resolved: xx/org/inter1/a-edge"]


def test_with_no_list_to_read_every_silent_router_is_missed(tmp_path, monkeypatch):
    sent = []
    presence = na.EdgePresence(clock=lambda: 1000.0)
    presence._gone_since["xx/org/a-edge"] = 0.0
    monkeypatch.setenv("POD_STATE_DIR", str(tmp_path))
    na.run_checks(na.Alerts(lambda title, *a: sent.append(title)), presence, own="", grace_s=60, signer_path="", signer_days=10, disk_pct=101, disk_paths=())
    assert sent == ["Edge router silent: xx/org/a-edge"]
