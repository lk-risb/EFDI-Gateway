"""The step-ca client: a machine asks the CA for its own certificate with a one-time token."""

import base64
import datetime
import hashlib
import json
import os
import pathlib
import sys

import pytest
from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.x509.oid import ExtendedKeyUsageOID, NameOID

ROOT = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "compose" / "zenoh-admin"))
os.environ.setdefault("ZENOH_ADMIN_DB_USER", "test")
os.environ.setdefault("ZENOH_ADMIN_DB_PASSWORD", "test")
os.environ.setdefault("ZENOH_ADMIN_SECRET_KEY", "test-secret")
os.environ.setdefault("PARTNER_NAMESPACE", "hq")

from api import step_ca_client as client  # noqa: E402


def make_token(claims: dict) -> str:
    def part(data: dict) -> str:
        return base64.urlsafe_b64encode(json.dumps(data).encode()).rstrip(b"=").decode()
    return f"{part({'alg': 'ES256'})}.{part(claims)}.signature"


def make_ca(name: str, issuer=None, issuer_key=None, ca=True):
    key = ec.generate_private_key(ec.SECP256R1())
    subject = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, name)])
    now = datetime.datetime.now(datetime.timezone.utc)
    builder = (
        x509.CertificateBuilder().subject_name(subject).issuer_name(issuer.subject if issuer else subject)
        .public_key(key.public_key()).serial_number(x509.random_serial_number())
        .not_valid_before(now - datetime.timedelta(minutes=1)).not_valid_after(now + datetime.timedelta(days=1))
        .add_extension(x509.BasicConstraints(ca=ca, path_length=None), critical=True)
        .add_extension(x509.ExtendedKeyUsage([ExtendedKeyUsageOID.CLIENT_AUTH]), critical=False)
        .add_extension(x509.SubjectKeyIdentifier.from_public_key(key.public_key()), critical=False)
        .add_extension(
            x509.AuthorityKeyIdentifier.from_issuer_public_key((issuer_key or key).public_key()), critical=False
        )
    )
    builder = builder.add_extension(
        x509.KeyUsage(
            digital_signature=not ca, content_commitment=False, key_encipherment=False, data_encipherment=False,
            key_agreement=False, key_cert_sign=ca, crl_sign=ca, encipher_only=False, decipher_only=False,
        ),
        critical=True,
    )
    if not ca:
        builder = builder.add_extension(x509.SubjectAlternativeName([x509.DNSName(name)]), critical=False)
    return builder.sign(issuer_key or key, hashes.SHA256()), key


def pem(certificate) -> bytes:
    return certificate.public_bytes(serialization.Encoding.PEM)


def test_token_claims_reads_the_name_and_rejects_garbage():
    assert client.token_claims(make_token({"sub": "SITE-A-EDGE", "sans": ["SITE-A-EDGE"]}))["sub"] == "SITE-A-EDGE"
    for bad in ("", "a.b", "a.!!!.c", make_token({"no": "subject"})):
        with pytest.raises(client.StepCAError):
            client.token_claims(bad)


def test_fingerprint_is_normalised_and_validated():
    digits = "ab" * 32
    assert client.normalize_fingerprint(":".join(digits[i:i + 2].upper() for i in range(0, 64, 2))) == digits
    with pytest.raises(client.StepCAError):
        client.normalize_fingerprint("abc")


def test_csr_carries_the_name_in_subject_and_san():
    csr_pem, key_pem = client.build_csr("gateway1", ["gateway1", "10.0.0.5"])
    csr = x509.load_pem_x509_csr(csr_pem)
    assert csr.subject.get_attributes_for_oid(NameOID.COMMON_NAME)[0].value == "gateway1"
    san = csr.extensions.get_extension_for_class(x509.SubjectAlternativeName).value
    assert [str(g.value) for g in san] == ["gateway1", "10.0.0.5"]
    assert serialization.load_pem_private_key(key_pem, None).public_key().public_numbers() == csr.public_key().public_numbers()


def test_chain_must_lead_to_the_root():
    root, root_key = make_ca("Root")
    intermediate, intermediate_key = make_ca("Intermediate", root, root_key)
    leaf, _ = make_ca("leaf", intermediate, intermediate_key, ca=False)
    client.verify_chain(pem(root), pem(leaf) + pem(intermediate))
    other_root, _ = make_ca("Other root")
    with pytest.raises(client.StepCAError):
        client.verify_chain(pem(other_root), pem(leaf) + pem(intermediate))
    with pytest.raises(client.StepCAError):
        client.verify_chain(pem(root), pem(leaf))     # the intermediate is missing


def test_a_root_that_does_not_match_the_fingerprint_is_refused(monkeypatch):
    root, _ = make_ca("Root")
    monkeypatch.setattr(client, "_get_json", lambda url, context, data=None: {"ca": pem(root).decode()})
    good = hashlib.sha256(root.public_bytes(serialization.Encoding.DER)).hexdigest()
    assert client.fetch_root("https://ca.example:9000", good) == pem(root)
    with pytest.raises(client.StepCAError):
        client.fetch_root("https://ca.example:9000", "0" * 64)


def test_only_https_is_accepted():
    with pytest.raises(client.StepCAError):
        client.request_certificate("http://ca.example:9000", "ab" * 32, make_token({"sub": "x"}))
