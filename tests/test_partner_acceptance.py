"""Acceptance run of the partner ACL on a REAL zenohd (the digest-pinned image), real mTLS, real clients.

Skipped without docker or the image. It builds two throwaway CAs and renders the router config from the real template
and `edge_acl`, then checks what each role may read and write. It also records what happens when a second CA is trusted
and issues a certificate with a listed partner's name (the common-name collision risk).
"""

import json
import os
import pathlib
import shutil
import socket
import subprocess
import sys
import tempfile
import time

import pytest

ROOT = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "compose" / "zenoh-admin"))
sys.path.insert(0, str(ROOT / "compose"))
os.environ.setdefault("ZENOH_ADMIN_DB_USER", "test")
os.environ.setdefault("ZENOH_ADMIN_DB_PASSWORD", "test")
os.environ.setdefault("ZENOH_ADMIN_SECRET_KEY", "test-secret")
os.environ.setdefault("PARTNER_NAMESPACE", "hq")

from api import router_config  # noqa: E402

# The router image compose builds (compose/zenoh-router: patched zenohd 1.10.2, hybrid post-quantum key exchange), built once if missing.
IMAGE = os.environ.get("EFDI_ZENOH_ROUTER_TAG", "efdi-zenoh-router:1.10.2-pq-crl-acl-3")


def _free_ports(n):
    """Free loopback ports for this run: fixed ones collided with a router left behind by an interrupted run (seen on a gateway, 2026-12-09)."""
    socks = [socket.socket() for _ in range(n)]
    for s in socks:
        s.bind(("127.0.0.1", 0))
    ports = [s.getsockname()[1] for s in socks]
    for s in socks:
        s.close()
    return ports


PORT, LOCAL, PORT2, LOCAL2 = _free_ports(4)
DATA = "XX/ORG/gateway1"
INBOUND = "XX/CMD"

zenoh = pytest.importorskip("zenoh")


def _docker_ready() -> bool:
    if not shutil.which("docker") or not shutil.which("openssl"):
        return False
    if subprocess.run(["docker", "image", "inspect", IMAGE], capture_output=True).returncode == 0:
        return True
    return subprocess.run(["docker", "build", "-q", "-t", IMAGE, str(ROOT / "compose" / "zenoh-router")],
                          capture_output=True).returncode == 0


pytestmark = pytest.mark.skipif(not _docker_ready(), reason="needs docker, openssl and a build of compose/zenoh-router")


def _sh(*cmd, cwd):
    subprocess.run(cmd, cwd=cwd, check=True, capture_output=True)


def _ca(d, name):
    _sh("openssl", "req", "-x509", "-newkey", "rsa:2048", "-nodes", "-keyout", f"{name}-key.pem", "-out", f"{name}.pem",
        "-days", "2", "-subj", f"/CN={name}", cwd=d)


def _leaf(d, ca, cn, out, san=False):
    _sh("openssl", "req", "-newkey", "rsa:2048", "-nodes", "-keyout", f"{out}-key.pem", "-out", f"{out}.csr", "-subj", f"/CN={cn}", cwd=d)
    ext = "subjectAltName=DNS:localhost,IP:127.0.0.1\nextendedKeyUsage=serverAuth,clientAuth\nsubjectKeyIdentifier=hash\nauthorityKeyIdentifier=keyid:always\n"   # OpenSSL 4 adds no key identifiers by itself
    pathlib.Path(d, f"{out}.ext").write_text(ext)
    _sh("openssl", "x509", "-req", "-in", f"{out}.csr", "-CA", f"{ca}.pem", "-CAkey", f"{ca}-key.pem", "-CAcreateserial", "-out", f"{out}.pem",
        "-days", "2", "-extfile", f"{out}.ext", cwd=d)


_COUNT = __import__("itertools").count()


class Net:
    """Throwaway PKI + router; `client(cert)` opens an mTLS client session as that certificate."""

    def __init__(self, tmp, partners, bundle_both, port=PORT, local=LOCAL, mutate=None):
        self.port, self.local_port = port, local
        d = self.dir = pathlib.Path(tmp)
        _ca(d, "ca1")
        _ca(d, "ca2")
        _leaf(d, "ca1", "gateway1", "server")
        for cn, out in (("rom-partner", "rom"), ("pol-partner", "pol"), ("xa-router1", "xa")):
            _leaf(d, "ca1", cn, out)
        _leaf(d, "ca2", "rom-partner", "rogue")
        tls = d / "tls"
        tls.mkdir()
        shutil.copy(d / "server.pem", tls / "pod-cert.pem")
        shutil.copy(d / "server-key.pem", tls / "pod-key.pem")
        roots = (d / "ca1.pem").read_text() + ((d / "ca2.pem").read_text() if bundle_both else "")
        (tls / "ca-roots.pem").write_text(roots)
        fields = router_config.ConfigFields(mtls_port=port, local_tcp_port=local, fabric_endpoint="", fabric_endpoints=[], fabric_tls_profile="efdi",
                                     partner_namespace="gateway1", inbound_namespace=INBOUND, namespace_prefix="XX/ORG",
                                     publish_prefix="XX/ORG", verify_name_on_connect=False, plugins_loading_enabled=False,
                                     partners=partners, trusted_peers=["xa-router1"])
        router_config.TEMPLATE_PATH = str(ROOT / "examples" / "zenoh-router.json5.tmpl")
        rendered = router_config.render(fields)
        (d / "config.json5").write_text(mutate(rendered) if mutate else rendered)
        self.name = f"acc-zenohd-{os.getpid()}-{next(_COUNT)}"
        subprocess.run(["docker", "run", "-d", "--rm", "--name", self.name, "--network", "host", "-v", f"{d}/config.json5:/etc/zenoh/config.json5:ro",
                        "-v", f"{tls}:/etc/zenoh/tls:ro", "--user", f"{os.getuid()}:{os.getgid()}", "--entrypoint", "/usr/local/bin/zenohd", IMAGE, "-c", "/etc/zenoh/config.json5"],
                       check=True, capture_output=True)
        self.sessions = []
        for _ in range(40):
            if subprocess.run(["docker", "logs", self.name], capture_output=True, text=True).stdout.count("can be reached") or \
               "reached" in subprocess.run(["docker", "logs", self.name], capture_output=True, text=True).stderr:
                break
            time.sleep(0.25)
        time.sleep(1)

    def client(self, cert):
        c = zenoh.Config()
        c.insert_json5("mode", '"client"')
        c.insert_json5("connect/endpoints", json.dumps([f"tls/127.0.0.1:{self.port}"]))
        for key, value in (("root_ca_certificate", str(self.dir / "ca1.pem")), ("connect_certificate", str(self.dir / f"{cert}.pem")),
                           ("connect_private_key", str(self.dir / f"{cert}-key.pem"))):
            c.insert_json5(f"transport/link/tls/{key}", json.dumps(value))
        c.insert_json5("transport/link/tls/enable_mtls", "true")
        c.insert_json5("transport/link/tls/verify_name_on_connect", "false")
        session = zenoh.open(c)
        self.sessions.append(session)
        return session

    def local(self):
        """A session on the local tcp listener: how this gateway's own services publish. A trusted peer may no longer write the data root
        (pod-upstream-no-own-write), so the gateway side of these tests is a local session, not the `xa-router1` certificate."""
        c = zenoh.Config()
        c.insert_json5("mode", '"client"')
        c.insert_json5("connect/endpoints", json.dumps([f"tcp/127.0.0.1:{self.local_port}"]))
        session = zenoh.open(c)
        self.sessions.append(session)
        return session

    def close(self):
        for session in self.sessions:
            try:
                session.close()
            except Exception:
                pass
        subprocess.run(["docker", "rm", "-f", self.name], capture_output=True)


def _listen(session, key):
    got = []
    sub = session.declare_subscriber(key, lambda sample: got.append((str(sample.key_expr), sample.payload.to_bytes())))
    return got, sub


@pytest.fixture(scope="module")
def net():
    with tempfile.TemporaryDirectory() as tmp:
        n = Net(tmp, ["rom-partner: air/**", "pol-partner"], bundle_both=False)
        try:
            yield n
        finally:
            n.close()


def test_partner_reads_its_scope_and_only_that(net):
    xa, rom, pol = net.local(), net.client("rom"), net.client("pol")
    rom_got, _s1 = _listen(rom, f"{DATA}/air/**")                          # inside its scope
    rom_wide, _s3 = _listen(rom, f"{DATA}/**")                              # wider than its scope: the whole subscription is refused
    rom_raw, _s4 = _listen(rom, f"{DATA}/raw/**")                           # outside its scope
    pol_got, _s2 = _listen(pol, f"{DATA}/**")
    time.sleep(1)
    xa.put(f"{DATA}/air/a/tracks/v1", b"air")
    xa.put(f"{DATA}/land/b/tracks/v1", b"land")
    xa.put(f"{DATA}/raw/asterix/cat48", b"raw")
    time.sleep(1.5)
    assert {k for k, _ in rom_got} == {f"{DATA}/air/a/tracks/v1"}
    assert {k for k, _ in rom_wide} <= {f"{DATA}/air/a/tracks/v1"} and rom_raw == []   # a wider subscription is delivered only inside the scope
    assert {k for k, _ in pol_got} == {f"{DATA}/air/a/tracks/v1", f"{DATA}/land/b/tracks/v1", f"{DATA}/raw/asterix/cat48"}


def test_partner_cannot_write_the_data_root_or_anyone_elses_inbound(net):
    xa, rom = net.client("xa"), net.client("rom")
    data_got, _s1 = _listen(xa, f"{DATA}/**")
    inbound_got, _s2 = _listen(xa, f"{INBOUND}/**")
    time.sleep(1)
    rom.put(f"{DATA}/air/forged/tracks/v1", b"forged")                      # data root: denied
    rom.put(f"{INBOUND}/pol-partner/x", b"other")                          # another partner's subspace: denied
    rom.put(f"{INBOUND}/rom-partner/x", b"own")                            # its own subspace: allowed
    time.sleep(1.5)
    assert data_got == []
    assert [k for k, _ in inbound_got] == [f"{INBOUND}/rom-partner/x"]


def test_partner_gets_no_router_admin_space(net):
    rom = net.client("rom")
    own = f"@/{rom.zid()}/"                                                 # the client's own session answers for itself; that is not the router
    from_router = [str(r.ok.key_expr) for r in rom.get("@/**", timeout=3) if r.ok and not str(r.ok.key_expr).startswith(own)]
    assert from_router == []


def test_second_trusted_ca_can_mint_a_listed_partners_name():
    """Records the common-name collision risk: with two CAs trusted, a certificate from the second one named like a partner IS that partner."""
    with tempfile.TemporaryDirectory() as tmp:
        n = Net(tmp, ["rom-partner"], bundle_both=True, port=PORT2, local=LOCAL2)
        try:
            xa = n.local()
            rogue_c = zenoh.Config()
            for key, value in (("mode", '"client"'), ("connect/endpoints", json.dumps([f"tls/127.0.0.1:{n.port}"])),
                               ("transport/link/tls/root_ca_certificate", json.dumps(str(n.dir / "ca1.pem"))),
                               ("transport/link/tls/connect_certificate", json.dumps(str(n.dir / "rogue.pem"))),
                               ("transport/link/tls/connect_private_key", json.dumps(str(n.dir / "rogue-key.pem"))),
                               ("transport/link/tls/enable_mtls", "true"), ("transport/link/tls/verify_name_on_connect", "false")):
                rogue_c.insert_json5(key, value)
            rogue = zenoh.open(rogue_c)
            n.sessions.append(rogue)
            got, _s = _listen(rogue, f"{DATA}/**")
            time.sleep(1)
            xa.put(f"{DATA}/air/a/tracks/v1", b"air")
            time.sleep(1.5)
            assert [k for k, _ in got] == [f"{DATA}/air/a/tracks/v1"]      # the rogue CA's "rom-partner" reads: the name is the identity
        finally:
            n.close()


def test_sixty_four_partners_in_one_config_start_a_real_router_and_still_enforce():
    """A country each (NATO has 32, one or two routers apiece): the generated ACL for 64 partners loads and the rules still bite."""
    partners = ["rom-partner: air/**", "pol-partner"] + [f"p{n:02d}-partner: air/**" for n in range(62)]
    with tempfile.TemporaryDirectory() as tmp:
        started = time.monotonic()
        n = Net(tmp, partners, bundle_both=False, port=PORT2, local=LOCAL2)
        try:
            size = (n.dir / "config.json5").stat().st_size
            xa, rom, rom_reader = n.local(), n.client("rom"), n.client("rom")     # a session also hears its own puts locally: read with another
            got, _s = _listen(rom_reader, f"{DATA}/air/**")
            wrote, _w = _listen(xa, f"{DATA}/**")
            time.sleep(1)
            xa.put(f"{DATA}/air/a/tracks/v1", b"air")
            rom.put(f"{DATA}/air/forged/tracks/v1", b"forged")
            time.sleep(1.5)
            assert [k for k, _ in got] == [f"{DATA}/air/a/tracks/v1"]
            assert [k for k, _ in wrote] == [f"{DATA}/air/a/tracks/v1"]          # the partner's write never arrived
            print(f"64 partners: config {size} bytes, router up and enforcing after {time.monotonic() - started:.1f}s")
            assert size < 400_000
        finally:
            n.close()


def test_the_why_evaluator_agrees_with_the_real_router(net):
    """api/access_tools.evaluate (the Config page's "why is this key allowed") against what a real zenohd does with the same ACL, in both directions."""
    import json5
    from api import access_tools
    access = json5.loads(pathlib.Path(net.dir, "config.json5").read_text())["access_control"]
    xa, rom, pol = net.local(), net.client("rom"), net.client("pol")
    seen_by_xa, _a = _listen(xa, f"{DATA}/**")
    seen_by_xa_in, _b = _listen(xa, f"{INBOUND}/**")
    rom_sees, _c = _listen(rom, f"{DATA}/air/**")               # a subscription wider than the partner's scope is refused whole, so stay inside it
    rom_raw, _c2 = _listen(rom, f"{DATA}/raw/**")               # and one outside it, which the router refuses
    pol_sees, _d = _listen(pol, f"{DATA}/**")
    time.sleep(1)
    puts = [("rom-partner", rom, f"{DATA}/air/forged/tracks/v1"), ("rom-partner", rom, f"{INBOUND}/rom-partner/x"),
            ("rom-partner", rom, f"{INBOUND}/pol-partner/x"), ("pol-partner", pol, f"{INBOUND}/pol-partner/y"),
            ("pol-partner", pol, f"{DATA}/land/forged/tracks/v1")]
    for _cn, session, key in puts:
        session.put(key, b"x")
    for key in (f"{DATA}/air/a/tracks/v1", f"{DATA}/land/b/tracks/v1", f"{DATA}/raw/asterix/cat48"):
        xa.put(key, b"x")
    time.sleep(2)
    got_by_xa = {k for k, _ in seen_by_xa} | {k for k, _ in seen_by_xa_in}
    for cn, _session, key in puts:                                              # a put from a partner: did it come in
        assert (access_tools.evaluate(access, cn, "tls", "put", "ingress", key)["decision"] == "allow") == (key in got_by_xa), (cn, key)
    for cn, seen in (("rom-partner", rom_sees + rom_raw), ("pol-partner", pol_sees)):     # a put by the gateway side: was it sent out to that partner
        delivered = {k for k, _ in seen}
        for key in (f"{DATA}/air/a/tracks/v1", f"{DATA}/land/b/tracks/v1", f"{DATA}/raw/asterix/cat48"):
            assert (access_tools.evaluate(access, cn, "tls", "put", "egress", key)["decision"] == "allow") == (key in delivered), (cn, key)
