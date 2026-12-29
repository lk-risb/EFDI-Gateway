"""scripts/pki/request-gateway-cert.py against a stub console: sign in, ask for the certificate, wait for the console, never print a secret."""
import http.server
import json
import os
import pathlib
import subprocess
import sys
import threading
import urllib.parse

SCRIPT = pathlib.Path(__file__).resolve().parents[1] / "scripts" / "pki" / "request-gateway-cert.py"


def serve(cert_status=200):
    seen = {}

    class H(http.server.BaseHTTPRequestHandler):
        def log_message(self, *a): pass

        def _send(self, code, body):
            data = json.dumps(body).encode()
            self.send_response(code); self.send_header("Content-Type", "application/json"); self.send_header("Content-Length", str(len(data))); self.end_headers(); self.wfile.write(data)

        def do_GET(self):
            self._send(200, {"enabled": False})

        def do_POST(self):
            raw = self.rfile.read(int(self.headers.get("Content-Length", 0))).decode()
            if self.path == "/auth/login":
                seen["login"] = json.loads(raw)
                self._send(200, {"access_token": "BEARER1"})
            elif self.path == "/api/certs/step-ca":
                seen["auth"] = self.headers.get("Authorization")
                seen["form"] = urllib.parse.parse_qs(raw)
                self._send(cert_status, {"ok": True} if cert_status == 200 else {"detail": "The token was made for 'other', not for 'gw'."})
            else:
                self._send(404, {})

    srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), H)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    return srv, seen


def run(srv, **env):
    e = {**os.environ, "EFDI_CONSOLE_URL": f"http://127.0.0.1:{srv.server_port}", "EFDI_ADMIN_USER": "admin", "EFDI_ADMIN_PASS": "PASSWORD-SECRET", "EFDI_STEP_TOKEN": "TOKEN-SECRET", "EFDI_POLL_S": "0.05", **env}
    return subprocess.run([sys.executable, str(SCRIPT), "https://ca1:9000", "a" * 64, "gw", "EFDI"], capture_output=True, text=True, env=e, timeout=30)


def test_installs_and_waits_for_the_console():
    srv, seen = serve()
    r = run(srv)
    srv.shutdown()
    assert r.returncode == 0, r.stderr
    assert seen["auth"] == "Bearer BEARER1" and seen["form"]["partner_namespace"] == ["gw"] and seen["form"]["token"] == ["TOKEN-SECRET"]
    assert "SECRET" not in r.stdout + r.stderr


def test_a_refusal_is_reported_without_the_token():
    srv, _ = serve(cert_status=400)
    r = run(srv)
    srv.shutdown()
    assert r.returncode == 1 and "made for 'other'" in r.stderr and "SECRET" not in r.stdout + r.stderr


def test_missing_secrets_are_a_usage_error():
    srv, _ = serve()
    r = run(srv, EFDI_STEP_TOKEN="")
    srv.shutdown()
    assert r.returncode == 2
