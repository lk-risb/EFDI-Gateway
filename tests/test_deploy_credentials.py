"""Deploy credentials: stored private on the gateway, handed only to a router that proves who it is with its certificate."""

import datetime
import os
import pathlib
import stat
import sys

import pytest
from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.x509.oid import NameOID

ROOT = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "compose" / "zenoh-admin"))
os.environ.setdefault("ZENOH_ADMIN_DB_USER", "test")
os.environ.setdefault("ZENOH_ADMIN_DB_PASSWORD", "test")
os.environ.setdefault("ZENOH_ADMIN_SECRET_KEY", "test-secret")
os.environ.setdefault("PARTNER_NAMESPACE", "hq")

from api import deploy_credentials as dc  # noqa: E402
from api.signed_command import CommandError, sign  # noqa: E402

NOW = 1_800_000_000.0


def _name(cn):
    return x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, cn)])


def _make_ca(cn="EFDI Test Root"):
    key = ec.generate_private_key(ec.SECP256R1())
    cert = (x509.CertificateBuilder().subject_name(_name(cn)).issuer_name(_name(cn)).public_key(key.public_key()).serial_number(1)
            .not_valid_before(datetime.datetime.fromtimestamp(NOW - 86400, datetime.timezone.utc))
            .not_valid_after(datetime.datetime.fromtimestamp(NOW + 86400, datetime.timezone.utc))
            .add_extension(x509.BasicConstraints(ca=True, path_length=None), critical=True)
            .add_extension(x509.KeyUsage(True, False, False, False, False, True, True, False, False), critical=True)
            .add_extension(x509.SubjectKeyIdentifier.from_public_key(key.public_key()), critical=False).sign(key, hashes.SHA256()))
    return key, cert


def _leaf(ca_key, ca_cert, cn):
    key = ec.generate_private_key(ec.SECP256R1())
    cert = (x509.CertificateBuilder().subject_name(_name(cn)).issuer_name(ca_cert.subject).public_key(key.public_key()).serial_number(2)
            .not_valid_before(datetime.datetime.fromtimestamp(NOW - 3600, datetime.timezone.utc))
            .not_valid_after(datetime.datetime.fromtimestamp(NOW + 3600, datetime.timezone.utc))
            .add_extension(x509.SubjectAlternativeName([x509.DNSName(cn)]), critical=False)
            .add_extension(x509.ExtendedKeyUsage([x509.oid.ExtendedKeyUsageOID.CLIENT_AUTH]), critical=False)
            .add_extension(x509.AuthorityKeyIdentifier.from_issuer_public_key(ca_key.public_key()), critical=False)
            .sign(ca_key, hashes.SHA256()))
    return (key.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8, serialization.NoEncryption()),
            cert.public_bytes(serialization.Encoding.PEM))


@pytest.fixture()
def world():
    ca_key, ca_cert = _make_ca()
    root = ca_cert.public_bytes(serialization.Encoding.PEM)
    dc._LAST_COUNTER.clear()

    def request(cn="SITE-A-01-edge", counter=1, issued=NOW, target="deploy-credentials", action="fetch", signer=None):
        key_pem, chain = signer or _leaf(ca_key, ca_cert, cn)
        return sign({"action": action, "target": target, "issued_at": issued, "counter": counter}, key_pem, chain)
    return root, request, (ca_key, ca_cert)


def test_a_router_with_a_valid_certificate_is_recognised(world):
    root, request, _ = world
    assert dc.authorize_router(request(), root, NOW) == "SITE-A-01-edge"


def test_only_router_names_are_served(world):
    root, request, _ = world
    for cn in ("gateway1", "someone-gateway", "admin"):
        with pytest.raises(CommandError):
            dc.authorize_router(request(cn), root, NOW)
    assert dc.authorize_router(request("Lab-EDGE"), root, NOW) == "Lab-EDGE"          # case-insensitive suffix, as for the Config page
    assert dc.authorize_router(request("SP-01-inter"), root, NOW) == "SP-01-inter"


def test_a_repeated_stale_wrong_or_foreign_request_is_refused(world):
    root, request, _ = world
    first = request(counter=5)
    assert dc.authorize_router(first, root, NOW)
    with pytest.raises(CommandError):
        dc.authorize_router(first, root, NOW)                              # a captured request cannot be replayed
    with pytest.raises(CommandError):
        dc.authorize_router(request(counter=4), root, NOW)                 # nor an older one
    with pytest.raises(CommandError):
        dc.authorize_router(request(counter=6, issued=NOW - 120), root, NOW)           # stale (more than 60 s)
    with pytest.raises(CommandError):
        dc.authorize_router(request(counter=7, target="SITE-A-01-edge"), root, NOW)  # a command meant for something else
    with pytest.raises(CommandError):
        dc.authorize_router(request(counter=8, action="restart"), root, NOW)
    other_key, other_cert = _make_ca("Someone Else")
    with pytest.raises(CommandError):
        dc.authorize_router(request(counter=9, signer=_leaf(other_key, other_cert, "SITE-A-01-edge")), root, NOW)   # not our CA


def test_the_stored_secret_is_private_and_the_status_never_carries_it(tmp_path, monkeypatch):
    import asyncio
    monkeypatch.setattr(dc, "_PATH", tmp_path / "deploy-credentials.json")
    assert asyncio.run(dc.status()) == {"configured": False, "host": None, "username": None, "updated_at": None}
    dc._write({"host": "git.example.test", "username": "efdi-deploy", "token": "tok-0123456789"})      # gitleaks:allow (a made-up test value)
    assert stat.S_IMODE((tmp_path / "deploy-credentials.json").stat().st_mode) == 0o600
    out = asyncio.run(dc.status())
    assert out["configured"] and out["host"] == "git.example.test" and "tok-0123456789" not in repr(out)      # gitleaks:allow (a made-up test value)


def test_input_rules():
    assert dc._HOST_RE.match("git.example.org") and dc._HOST_RE.match("forgejo.lan:3000")
    for bad in ("https://git.example.org", "git.example.org/x", "a b", "", "-x.org"):
        assert not dc._HOST_RE.match(bad), bad
    assert dc._USER_RE.match("efdi-deploy") and not dc._USER_RE.match("a b")
    assert dc._TOKEN_RE.match("0123456789abcdef") and not dc._TOKEN_RE.match("short") and not dc._TOKEN_RE.match("has space in it 12345")


class FakeDb:
    def __init__(self):
        self.audit = []

    def add(self, row):
        self.audit.append((row.action, row.detail))

    async def get(self, model, key):               # the register: nobody is revoked in these tests
        return None

    async def commit(self):
        pass


class FakeRequest:
    def __init__(self, envelope):
        self._body = __import__("json").dumps(envelope).encode()

    async def body(self):
        return self._body


def test_a_router_thrown_out_of_the_list_gets_nothing_and_the_refusal_is_audited(world, tmp_path, monkeypatch):
    import asyncio
    from fastapi import HTTPException, Response
    root, request, _ = world
    monkeypatch.setattr(dc, "_PATH", tmp_path / "deploy-credentials.json")
    monkeypatch.setattr(dc, "_ca_root", lambda: root)
    monkeypatch.setattr("time.time", lambda: NOW)           # the test certificates are valid around NOW
    dc._write({"host": "git.example.test", "username": "efdi-deploy", "token": "tok-0123456789"})      # gitleaks:allow (a made-up test value)
    db = FakeDb()

    monkeypatch.setattr(dc, "allowed_router_names", lambda: {"site-a-01-edge"})
    served = asyncio.run(dc.fetch(FakeRequest(request(counter=1)), Response(), db))
    assert served == {"host": "git.example.test", "username": "efdi-deploy", "password": "tok-0123456789"}      # gitleaks:allow (a made-up test value)
    assert db.audit[-1] == ("deploy_credentials_served", "router=SITE-A-01-edge host=git.example.test") and "tok-" not in repr(db.audit)

    monkeypatch.setattr(dc, "allowed_router_names", lambda: set())                  # taken off the list (or the config cannot be read)
    with pytest.raises(HTTPException) as refused:
        asyncio.run(dc.fetch(FakeRequest(request(counter=2)), Response(), db))
    assert refused.value.status_code == 403 and db.audit[-1][0] == "deploy_credentials_refused"
    assert "tok-" not in repr(refused.value.detail)


def test_a_t2_gets_no_credential_whatever_its_name(world, monkeypatch):
    """`u1-inter` ends like a router's name. Its certificate comes from its own CA, which our CA signs with a limit: nothing it issues is a login here."""
    root, request, (ca_key, ca_cert) = world
    t2_key, t2_cert = _make_ca("CA of u1-inter")
    limited = (x509.CertificateBuilder().subject_name(t2_cert.subject).issuer_name(ca_cert.subject).public_key(t2_key.public_key()).serial_number(3)
               .not_valid_before(t2_cert.not_valid_before_utc).not_valid_after(t2_cert.not_valid_after_utc)
               .add_extension(x509.BasicConstraints(ca=True, path_length=0), critical=True)
               .add_extension(x509.KeyUsage(True, False, False, False, False, True, True, False, False), critical=True)
               .add_extension(x509.ExtendedKeyUsage([x509.oid.ExtendedKeyUsageOID.CODE_SIGNING]), critical=False)
               .add_extension(x509.SubjectKeyIdentifier.from_public_key(t2_key.public_key()), critical=False)
               .add_extension(x509.AuthorityKeyIdentifier.from_issuer_public_key(ca_key.public_key()), critical=False).sign(ca_key, hashes.SHA256()))
    for cn in ("u1-inter", "u1-inter-router1", "inter1", "radar1-edge"):
        key, leaf = _leaf(t2_key, t2_cert, cn)
        for chain in (leaf, leaf + limited.public_bytes(serialization.Encoding.PEM)):
            with pytest.raises(CommandError):
                dc.authorize_router(request(signer=(key, chain)), root, NOW)

    from api import router_config
    monkeypatch.setattr(router_config, "read_fields", lambda: type("F", (), {"edge_routers": ["xx/org/u1-inter/radar1-edge", "xx/org/a-edge"], "trusted_peers": ["swarm1"]}))
    assert dc.allowed_router_names() == {"a-edge"}
