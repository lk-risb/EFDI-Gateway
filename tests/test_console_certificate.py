"""The console's certificate: the one in /etc/efdi/console when a person or a job put it there, else one of Caddy's own CA, so a gateway without a CA still has
its console. The test with the real Caddy is opt-in (EFDI_E2E=1, docker, openssl), about 20 s."""
import os
import shutil
import subprocess
import time
from pathlib import Path

import pytest
import yaml

ROOT = Path(__file__).resolve().parents[1]
PROXY = yaml.safe_load((ROOT / "compose/docker-compose.yml").read_text(encoding="utf-8"))["services"]["zenoh-admin-proxy"]
CADDYFILE = ROOT / "compose/zenoh-admin/Caddyfile"
PORT, NAME = 21414, "efdi-test-console-certificate"


def run(*words, **more):
    return subprocess.run([str(w) for w in words], capture_output=True, text=True, timeout=120, **more)


def test_the_proxy_has_the_folder_and_docker_makes_it_when_it_is_missing():
    """Caddy does not start when the folder is not there. The short form of a volume makes it."""
    assert "/etc/efdi/console:/etc/efdi/console:ro" in PROXY["volumes"]
    assert "load /etc/efdi/console" in CADDYFILE.read_text(encoding="utf-8")


@pytest.fixture
def console(tmp_path):
    folder = tmp_path / "console"
    folder.mkdir()
    run("docker", "rm", "-f", NAME)
    config = tmp_path / "Caddyfile"
    config.write_text(CADDYFILE.read_text(encoding="utf-8").replace("{\n", "{\n\tadmin 127.0.0.1:21019\n", 1), encoding="utf-8")
    start = run("docker", "run", "-d", "--name", NAME, "--network", "host", "-e", f"ZENOH_ADMIN_PORT={PORT}", "-e", "ZENOH_ADMIN_HTTPS_PORT=21443",
                "-v", f"{config}:/etc/caddy/Caddyfile:ro", "-v", f"{folder}:/etc/efdi/console:ro", PROXY["image"])
    assert start.returncode == 0, start.stderr
    time.sleep(3)
    yield folder
    run("docker", "rm", "-f", NAME)


def put(folder, name):
    """A certificate for 127.0.0.2 and gateway.example.org, with its key in the same file."""
    made = run("openssl", "req", "-x509", "-newkey", "ec", "-pkeyopt", "ec_paramgen_curve:P-256", "-nodes", "-days", "2", "-subj", f"/CN={name}",
               "-addext", "subjectAltName=DNS:gateway.example.org,IP:127.0.0.2", "-keyout", "-", "-out", "-", cwd=folder.parent)
    assert made.returncode == 0, made.stderr
    (folder / "console.pem").write_text(made.stdout)


def issuer(address, *more):
    shown = run("openssl", "s_client", "-connect", f"{address}:{PORT}", *more, stdin=subprocess.DEVNULL).stdout
    return run("openssl", "x509", "-noout", "-issuer", input=shown).stdout


@pytest.mark.skipif(os.environ.get("EFDI_E2E") != "1" or not shutil.which("docker") or not shutil.which("openssl"), reason="opt-in: EFDI_E2E=1, docker, openssl")
def test_the_real_caddy_takes_the_certificate_and_a_renewed_one_without_a_restart(console):
    def reload():
        done = run("docker", "exec", NAME, "caddy", "reload", "--force", "--config", "/etc/caddy/Caddyfile", "--address", "127.0.0.1:21019")
        assert done.returncode == 0, done.stderr
    assert "Caddy Local Authority" in issuer("127.0.0.2")                                     # nothing there: its own CA
    put(console, "first")
    run("docker", "restart", "-t", "2", NAME)                                              # the first one: Caddy keeps what it made for an address
    time.sleep(3)
    assert "first" in issuer("127.0.0.2") and "first" in issuer("127.0.0.1", "-servername", "gateway.example.org")
    assert "Caddy Local Authority" in issuer("127.0.0.1")                                     # an address that is not in it still opens
    started = run("docker", "inspect", "-f", "{{.State.StartedAt}}", NAME).stdout
    put(console, "second")
    reload()
    assert "second" in issuer("127.0.0.2") and run("docker", "inspect", "-f", "{{.State.StartedAt}}", NAME).stdout == started
    (console / "console.pem").write_text("not a certificate")
    assert run("docker", "exec", NAME, "caddy", "reload", "--force", "--config", "/etc/caddy/Caddyfile", "--address", "127.0.0.1:21019").returncode != 0
    assert "second" in issuer("127.0.0.2")                                                  # a broken file changes nothing while it runs
