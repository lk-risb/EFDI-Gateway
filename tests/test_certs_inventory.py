"""Installed-material inventory: describes certificates and keys, never returns key bytes, notices a key that does not match."""

import datetime
import json
import os
import pathlib
import sys

from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.x509.oid import NameOID

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1] / "compose" / "zenoh-admin"))
for k, v in (("ZENOH_ADMIN_DB_USER", "test"), ("ZENOH_ADMIN_DB_PASSWORD", "test"), ("ZENOH_ADMIN_SECRET_KEY", "test-secret"), ("PARTNER_NAMESPACE", "hq")):
    os.environ.setdefault(k, v)
from api import certs_inventory as ci  # noqa: E402


def make(tmp_path, name="gateway1", key=None, days=30):
    key = key or ec.generate_private_key(ec.SECP256R1())
    subject = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, name)])
    now = datetime.datetime.now(datetime.timezone.utc)
    cert = (x509.CertificateBuilder().subject_name(subject).issuer_name(subject).public_key(key.public_key()).serial_number(255)
            .not_valid_before(now).not_valid_after(now + datetime.timedelta(days=days))
            .add_extension(x509.SubjectAlternativeName([x509.DNSName(name), x509.DNSName("gw.example")]), critical=False).sign(key, hashes.SHA256()))
    (tmp_path / "cert.pem").write_bytes(cert.public_bytes(serialization.Encoding.PEM))
    (tmp_path / "key.pem").write_bytes(key.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8, serialization.NoEncryption()))
    return key


def test_certificate_is_described_and_key_bytes_never_appear(tmp_path):
    make(tmp_path)
    info = ci._set(str(tmp_path), "cert.pem", "cert.pem", "key.pem")
    cert = info["certificate"]["certificates"][0]
    assert cert["subject"] == "gateway1" and cert["serial"] == "ff" and cert["sans"] == ["gateway1", "gw.example"] and 29 < cert["days_left"] <= 30
    assert info["private_key"] == {"present": True, "type": "EC secp256r1", "matches_certificate": True}
    assert "PRIVATE KEY" not in json.dumps(info) and len(cert["sha256"]) == 64


def test_a_key_that_does_not_belong_to_the_certificate_is_flagged(tmp_path):
    make(tmp_path)
    (tmp_path / "key.pem").write_bytes(ec.generate_private_key(ec.SECP256R1()).private_bytes(
        serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8, serialization.NoEncryption()))
    assert ci.describe_key_file(str(tmp_path / "key.pem"), str(tmp_path / "cert.pem"))["matches_certificate"] is False


def test_missing_and_garbage_files_are_reported_not_raised(tmp_path):
    assert ci.describe_certificate_file(str(tmp_path / "none.pem")) == {"present": False}
    (tmp_path / "bad.pem").write_text("not pem")
    assert ci.describe_certificate_file(str(tmp_path / "bad.pem"))["error"]
    assert ci.describe_key_file(str(tmp_path / "none.pem"), "x") == {"present": False}


def test_the_dashboard_warns_before_the_end_by_the_life_of_the_certificate(tmp_path, monkeypatch):
    """A certificate of 30 days renews itself when a third is left: a warning at 30 days would be there from its first day."""
    from api import health
    monkeypatch.setattr(health, "CERT_PATHS", [("pod-cert", str(tmp_path / "cert.pem"))])
    for life, warn in ((30, 7), (365, 30), (1, 0)):
        make(tmp_path, days=life)
        assert [(c["name"], c["warn_days"]) for c in health._get_cert_expirations()] == [("pod-cert", warn)]
