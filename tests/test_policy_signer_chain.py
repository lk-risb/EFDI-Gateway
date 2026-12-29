"""The policy signer's issuer (api/pki.py _local_router_ca): a node-CA signer carries its issuer in its own file, so a renewal at
another node CA (the CA mesh) keeps the trust bootstrap working; an old init-policy-signer.sh signer falls back to the router CA file."""

import datetime
import os
import pathlib
import sys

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

from api import pki  # noqa: E402

NOW = datetime.datetime.now(datetime.timezone.utc)


def _cert(cn, key, issuer_cn, issuer_key, ca, uri=None):
    builder = (x509.CertificateBuilder()
               .subject_name(x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, cn)]))
               .issuer_name(x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, issuer_cn)]))
               .public_key(key.public_key()).serial_number(x509.random_serial_number())
               .not_valid_before(NOW - datetime.timedelta(minutes=1)).not_valid_after(NOW + datetime.timedelta(days=30))
               .add_extension(x509.BasicConstraints(ca=ca, path_length=1 if ca else None), critical=True))
    if uri:
        builder = builder.add_extension(x509.SubjectAlternativeName([x509.UniformResourceIdentifier(uri)]), critical=False)
    return builder.sign(issuer_key, hashes.SHA256())


def _pem(*certs):
    return b"".join(c.public_bytes(serialization.Encoding.PEM) for c in certs)


def _setup(tmp_path, monkeypatch, with_chain):
    old_key, node_key, signer_key = (ec.generate_private_key(ec.SECP256R1()) for _ in range(3))
    old_ca = _cert("efdi-ca-old", old_key, "efdi-ca-old", old_key, ca=True)
    node_ca = _cert("EFDI Node CA 4", node_key, "EFDI Root CA", node_key, ca=True)
    issuer, issuer_key = (node_ca, node_key) if with_chain else (old_ca, old_key)
    signer = _cert("gateway4-policy1", signer_key, issuer.subject.rfc4514_string()[3:], issuer_key, ca=False,
                   uri="spiffe://efdi.global/router/xx/org/unit/gateway4")
    (tmp_path / "ca.pem").write_bytes(_pem(old_ca))
    (tmp_path / "signer.pem").write_bytes(_pem(signer, node_ca) if with_chain else _pem(signer))
    monkeypatch.setattr(pki, "_ROUTER_CA_CERT", tmp_path / "ca.pem")
    monkeypatch.setattr(pki, "_POLICY_CERT", tmp_path / "signer.pem")
    return signer, node_ca, old_ca


def test_a_node_ca_signer_brings_its_own_issuer(tmp_path, monkeypatch):
    signer, node_ca, _ = _setup(tmp_path, monkeypatch, with_chain=True)
    ca, pem = pki._local_router_ca()
    assert ca == node_ca and x509.load_pem_x509_certificate(pem.encode()) == node_ca
    pki._verify_direct_signature(signer, ca)          # raises when the issuer is wrong


def test_an_old_signer_without_a_chain_uses_the_router_ca_file(tmp_path, monkeypatch):
    signer, _, old_ca = _setup(tmp_path, monkeypatch, with_chain=False)
    ca, _ = pki._local_router_ca()
    assert ca == old_ca
    pki._verify_direct_signature(signer, ca)
