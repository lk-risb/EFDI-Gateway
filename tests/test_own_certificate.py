"""scripts/pki/own-certificate.sh: a gateway without anybody else's CA makes its own, gets a real certificate through the console, and can sign for its routers."""
import email
import http.server
import json
import os
import shutil
import subprocess
import threading
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]


class Console:
    """What the console answers to scripts/pki/request-gateway-cert.py; keeps the last upload."""

    def __init__(self, status=200):
        outer = self
        self.form, self.auth = {}, ""

        class Handler(http.server.BaseHTTPRequestHandler):
            def log_message(self, *a): pass

            def answer(self, code, body):
                data = json.dumps(body).encode()
                self.send_response(code)
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)

            def do_GET(self):
                self.answer(200, {"enabled": False})

            def do_POST(self):
                raw = self.rfile.read(int(self.headers["Content-Length"]))
                if self.path == "/auth/login":
                    return self.answer(200, {"access_token": "BEARER1"})
                assert self.path == "/api/certs/bootstrap"
                outer.auth = self.headers["Authorization"]
                message = email.message_from_bytes(b"Content-Type: " + self.headers["Content-Type"].encode() + b"\r\n\r\n" + raw)
                outer.form = {part.get_param("name", header="content-disposition"): part.get_payload(decode=True) for part in message.get_payload()}
                self.answer(status, {"status": "applied"} if status == 200 else {"detail": "Router did not come up on the new certs"})
        self.server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        threading.Thread(target=self.server.serve_forever, daemon=True).start()


@pytest.fixture
def repo(tmp_path):
    """A gateway as install.sh leaves it: compose/.env and the throwaway certificate."""
    for name in ("scripts/pki/own-certificate.sh", "scripts/pki/request-gateway-cert.py", "scripts/gen-certs.sh", "scripts/_env.sh"):
        (tmp_path / name).parent.mkdir(parents=True, exist_ok=True)
        shutil.copy(ROOT / name, tmp_path / name)
    (tmp_path / "compose").mkdir()
    (tmp_path / "compose/.env").write_text(f"BUNDLE_DIR={tmp_path}/certs\nNAMESPACE_PREFIX=xx/org\nPARTNER_NAMESPACE=gateway9\nZENOH_ADMIN_FIRST_USER=admin\n")
    (tmp_path / "certs/identity").mkdir(parents=True)
    (tmp_path / "certs/identity/efdi-ca-root.pem").write_text("throwaway")
    return tmp_path


def run(repo, *args, console=None, **env):
    return subprocess.run(["bash", str(repo / "scripts/pki/own-certificate.sh"), *args], capture_output=True, text=True, timeout=60, stdin=subprocess.DEVNULL,
                          env={"PATH": os.environ["PATH"], "HOME": str(repo), "EFDI_ADMIN_USER": "admin", "EFDI_ADMIN_PASS": "PASSWORD-SECRET", "EFDI_POLL_S": "0.05",
                               "EFDI_CONSOLE_URL": f"http://127.0.0.1:{console.server.server_port}" if console else "http://127.0.0.1:1", **env})


def openssl(*args, data=None):
    return subprocess.run(["openssl", *args], input=data, capture_output=True)


def test_the_console_gets_a_certificate_of_a_ca_made_here(repo):
    console = Console()
    done = run(repo, "gateway9", "192.0.2.7", console=console)
    assert done.returncode == 0, done.stdout + done.stderr
    assert "SECRET" not in done.stdout + done.stderr and console.auth == "Bearer BEARER1"
    assert console.form["partner_namespace"] == b"gateway9" and console.form["namespace_prefix"] == b"xx/org"
    (repo / "ca.pem").write_bytes(console.form["ca_root"])
    (repo / "leaf.pem").write_bytes(console.form["certificate"])
    assert openssl("verify", "-CAfile", str(repo / "ca.pem"), "-verify_ip", "192.0.2.7", str(repo / "leaf.pem")).returncode == 0
    assert openssl("x509", "-pubkey", "-noout", data=console.form["certificate"]).stdout == openssl("pkey", "-pubout", data=console.form["private_key"]).stdout
    assert b"EFDI-Bootstrap" not in openssl("x509", "-issuer", "-noout", data=console.form["certificate"]).stdout
    keys = list(repo.rglob("efdi-ca-root-key.pem"))
    assert len(keys) == 1 and keys[0].stat().st_mode & 0o777 == 0o600 and "identity" not in keys[0].parts      # the console mounts identity/
    assert (repo / "certs/identity/efdi-ca-root.pem").read_text() == "throwaway"                               # the console writes there itself


def test_running_it_again_renews_the_certificate_and_keeps_the_ca(repo):
    console = Console()
    assert run(repo, "gateway9", console=console).returncode == 0
    first = dict(console.form)
    assert run(repo, console=console).returncode == 0      # no name: this gateway's own
    assert console.form["partner_namespace"] == b"gateway9"
    assert console.form["ca_root"] == first["ca_root"] and console.form["certificate"] != first["certificate"]


def test_a_certificate_for_another_router_goes_to_nobody_but_the_operator(repo):
    done = run(repo, "--for", "site-a-edge", "192.0.2.9")
    assert done.returncode == 0, done.stdout + done.stderr
    folder = repo / "certs/own-ca/routers/site-a-edge"
    assert sorted(p.name for p in folder.iterdir()) == ["efdi-ca-root.pem", "site-a-edge-cert.pem", "site-a-edge-key.pem"]
    assert str(folder) in done.stdout and folder.stat().st_mode & 0o777 == 0o700
    assert openssl("verify", "-CAfile", str(folder / "efdi-ca-root.pem"), str(folder / "site-a-edge-cert.pem")).returncode == 0


@pytest.mark.parametrize("args", [["../x"], ["a b"], ["--for"], ["--for", "a/b"], ["-x"]])
def test_a_wrong_name_makes_nothing(repo, args):
    assert run(repo, *args).returncode == 2
    assert not (repo / "certs/own-ca").exists()


def test_a_refusal_of_the_console_is_a_failure(repo):
    done = run(repo, "gateway9", console=Console(status=409))
    assert done.returncode == 1 and "did not come up" in done.stderr
