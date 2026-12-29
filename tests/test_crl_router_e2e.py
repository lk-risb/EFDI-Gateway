"""The gateway router with a rendered config and a real CRL (image 1.10.2-pq-crl): a revoked edge certificate is refused, a valid one
connects. Opt-in (EFDI_E2E=1; needs docker, openssl and a build of compose/zenoh-router), about 20 seconds."""

import datetime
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
IMAGE = os.environ.get("EFDI_ZENOH_ROUTER_TAG", "efdi-zenoh-router:1.10.2-pq-crl-acl-3")
zenoh = pytest.importorskip("zenoh")
x509 = pytest.importorskip("cryptography.x509")
pytestmark = pytest.mark.skipif(os.environ.get("EFDI_E2E") != "1" or not shutil.which("docker") or not shutil.which("openssl"),
                                reason="opt-in: EFDI_E2E=1, docker, openssl, a build of compose/zenoh-router")

sys.path.insert(0, str(ROOT / "compose" / "zenoh-admin"))
for k, v in (("ZENOH_ADMIN_DB_USER", "test"), ("ZENOH_ADMIN_DB_PASSWORD", "test"), ("ZENOH_ADMIN_SECRET_KEY", "test-secret"), ("PARTNER_NAMESPACE", "hq")):
    os.environ.setdefault(k, v)
from api import router_config  # noqa: E402

GW_TLS, GW_LOCAL = 17590, 17591


def sh(*cmd, cwd):
    subprocess.run(cmd, cwd=cwd, check=True, capture_output=True)


def leaf(d, cn):
    sh("openssl", "req", "-newkey", "rsa:2048", "-nodes", "-keyout", f"{cn}-key.pem", "-out", f"{cn}.csr", "-subj", f"/CN={cn}", cwd=d)
    pathlib.Path(d, f"{cn}.ext").write_text("subjectAltName=DNS:localhost,IP:127.0.0.1\nkeyUsage=critical,digitalSignature\n"
                                            "extendedKeyUsage=serverAuth,clientAuth\nsubjectKeyIdentifier=hash\nauthorityKeyIdentifier=keyid:always\n")
    sh("openssl", "x509", "-req", "-in", f"{cn}.csr", "-CA", "ca.pem", "-CAkey", "ca-key.pem", "-CAcreateserial", "-out", f"{cn}.pem", "-days", "2",
       "-extfile", f"{cn}.ext", cwd=d)


def crl_revoking(d, cn) -> bytes:
    from cryptography.hazmat.primitives import hashes, serialization
    ca_cert = x509.load_pem_x509_certificate((d / "ca.pem").read_bytes())
    ca_key = serialization.load_pem_private_key((d / "ca-key.pem").read_bytes(), password=None)
    revoked = x509.load_pem_x509_certificate((d / f"{cn}.pem").read_bytes())
    now = datetime.datetime.now(datetime.timezone.utc)
    b = (x509.CertificateRevocationListBuilder().issuer_name(ca_cert.subject).last_update(now).next_update(now + datetime.timedelta(days=1))
         .add_revoked_certificate(x509.RevokedCertificateBuilder().serial_number(revoked.serial_number).revocation_date(now).build())
         .add_extension(x509.CRLNumber(1), critical=False))
    return b.sign(ca_key, hashes.SHA256()).public_bytes(serialization.Encoding.PEM)


def wait_port(port, timeout=20):
    end = time.time() + timeout
    while time.time() < end:
        with socket.socket() as s:
            s.settimeout(0.3)
            if s.connect_ex(("127.0.0.1", port)) == 0:
                return True
        time.sleep(0.3)
    return False


def connects(d, cn) -> bool:
    conf = zenoh.Config.from_json5(
        '{mode: "client", connect: {endpoints: ["tls/127.0.0.1:%d"], timeout_ms: 4000}, scouting: {multicast: {enabled: false}},'
        ' transport: {link: {tls: {root_ca_certificate: "%s/ca.pem", connect_certificate: "%s/%s.pem", connect_private_key: "%s/%s-key.pem",'
        ' enable_mtls: true, verify_name_on_connect: false}}}}' % (GW_TLS, d, d, cn, d, cn))
    try:
        zenoh.open(conf).close()
        return True
    except zenoh.ZError:
        return False


def test_a_revoked_edge_is_refused_and_a_valid_one_connects():
    d = pathlib.Path(tempfile.mkdtemp(prefix="efdi-crl-e2e-"))
    name = f"e2e-crl-gw-{os.getpid()}"
    try:
        sh("openssl", "req", "-x509", "-newkey", "rsa:2048", "-nodes", "-keyout", "ca-key.pem", "-out", "ca.pem", "-days", "2", "-subj", "/CN=ca",
           "-addext", "keyUsage=critical,keyCertSign,cRLSign", "-addext", "subjectKeyIdentifier=hash", cwd=d)
        for cn in ("gateway1", "good-edge", "stolen-edge"):
            leaf(d, cn)
        tls = d / "tls"
        tls.mkdir()
        for src, dst in (("gateway1.pem", "pod-cert.pem"), ("gateway1-key.pem", "pod-key.pem"), ("ca.pem", "ca-roots.pem")):
            shutil.copy(d / src, tls / dst)
        (tls / "crl.pem").write_bytes(crl_revoking(d, "stolen-edge"))
        router_config.TEMPLATE_PATH = str(ROOT / "examples" / "zenoh-router.json5.tmpl")
        router_config.CRL_PATH = str(tls / "crl.pem")
        fields = router_config.ConfigFields(mtls_port=GW_TLS, local_tcp_port=GW_LOCAL, fabric_endpoint="", fabric_endpoints=[], fabric_tls_profile="efdi",
                                     partner_namespace="gateway1", inbound_namespace="XX/IN", namespace_prefix="XX/ORG", publish_prefix="XX/ORG",
                                     verify_name_on_connect=False, plugins_loading_enabled=False)
        rendered = router_config.render(fields)
        assert 'revocation_list: "/etc/zenoh/tls/crl.pem"' in rendered
        (d / "gw.json5").write_text(rendered)
        for f in d.rglob("*"):
            f.chmod(0o755 if f.is_dir() else 0o644)      # the image runs zenohd as 10001
        subprocess.run(["docker", "run", "-d", "--rm", "--name", name, "--network", "host", "-v", f"{d}/gw.json5:/etc/zenoh/config.json5:ro",
                        "-v", f"{tls}:/etc/zenoh/tls:ro", IMAGE, "-c", "/etc/zenoh/config.json5"], check=True, capture_output=True)
        assert wait_port(GW_TLS) and wait_port(GW_LOCAL), subprocess.run(["docker", "logs", name], capture_output=True, text=True).stderr[-800:]
        assert connects(d, "good-edge")
        assert not connects(d, "stolen-edge")
    finally:
        subprocess.run(["docker", "rm", "-f", name], capture_output=True)
        shutil.rmtree(d, ignore_errors=True)
