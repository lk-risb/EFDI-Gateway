"""Ask a Smallstep step-ca for a certificate directly, with a one-time token (the HTTP flow `step ca certificate --token` follows).

The token is made by whoever holds the CA's provisioner password (scripts/pki/new-token.sh). It names the machine, works once and
expires in minutes, so holding it proves nothing after use. The private key is generated here and never leaves; the CA root is
fetched and checked against the fingerprint that the operator typed, so nothing is trusted on the way in.
"""

from __future__ import annotations

import base64
import hashlib
import ipaddress
import json
import re
import ssl
import urllib.error
import urllib.request
from dataclasses import dataclass

from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.x509.oid import NameOID
from cryptography.x509.verification import PolicyBuilder, Store, VerificationError

_TIMEOUT_S = 15
_MAX_RESPONSE = 256 * 1024
_FINGERPRINT_RE = re.compile(r"^[0-9a-f]{64}$")
_NAME_RE = re.compile(r"^[A-Za-z0-9._-]{1,64}$")


class StepCAError(Exception):
    """A request the CA refused, or an answer that could not be trusted. The message is safe to show to the operator."""


@dataclass
class IssuedCertificate:
    name: str
    certificate_pem: bytes   # the certificate, then the intermediate(s)
    key_pem: bytes           # unencrypted PKCS#8, as the Zenoh router reads it
    root_pem: bytes
    not_after: str


def normalize_fingerprint(value: str) -> str:
    fingerprint = value.replace(":", "").strip().lower()
    if not _FINGERPRINT_RE.fullmatch(fingerprint):
        raise StepCAError("The fingerprint must be 64 hex digits (the sha256 of the CA's root certificate).")
    return fingerprint


def token_claims(token: str) -> dict:
    """The claims of the one-time token, unverified: only to learn which name it was made for (the CA does the verifying)."""
    parts = token.strip().split(".")
    if len(parts) != 3:
        raise StepCAError("That is not a step-ca token (three dot-separated parts expected).")
    try:
        padded = parts[1] + "=" * (-len(parts[1]) % 4)
        claims = json.loads(base64.urlsafe_b64decode(padded))
    except (ValueError, UnicodeDecodeError) as exc:
        raise StepCAError("The token could not be read.") from exc
    if not isinstance(claims, dict) or not isinstance(claims.get("sub"), str):
        raise StepCAError("The token names no subject.")
    return claims


def _san(name: str) -> x509.GeneralName:
    try:
        return x509.IPAddress(ipaddress.ip_address(name))
    except ValueError:
        return x509.DNSName(name)


def build_csr(subject: str, sans: list[str]) -> tuple[bytes, bytes]:
    """(csr_pem, key_pem) for a fresh P-256 key, named as the token says."""
    key = ec.generate_private_key(ec.SECP256R1())
    csr = (
        x509.CertificateSigningRequestBuilder()
        .subject_name(x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, subject)]))
        .add_extension(x509.SubjectAlternativeName([_san(name) for name in (sans or [subject])]), critical=False)
        .sign(key, hashes.SHA256())
    )
    return (
        csr.public_bytes(serialization.Encoding.PEM),
        key.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8, serialization.NoEncryption()),
    )


def _get_json(url: str, context: ssl.SSLContext, data: dict | None = None) -> dict:
    body = json.dumps(data).encode() if data is not None else None
    request = urllib.request.Request(url, data=body, headers={"Content-Type": "application/json"} if body else {})
    try:
        with urllib.request.urlopen(request, timeout=_TIMEOUT_S, context=context) as response:
            raw = response.read(_MAX_RESPONSE + 1)
    except urllib.error.HTTPError as exc:
        detail = exc.read(2048).decode("utf-8", "replace")
        try:
            detail = json.loads(detail).get("message") or detail
        except ValueError:
            pass
        raise StepCAError(f"The CA answered {exc.code}: {str(detail)[:200]}") from exc
    except (urllib.error.URLError, OSError, ssl.SSLError) as exc:
        raise StepCAError(f"Could not reach the CA: {getattr(exc, 'reason', exc)}") from exc
    if len(raw) > _MAX_RESPONSE:
        raise StepCAError("The CA's answer is too large.")
    try:
        return json.loads(raw)
    except ValueError as exc:
        raise StepCAError("The CA's answer is not JSON.") from exc


def fetch_root(ca_url: str, fingerprint: str) -> bytes:
    """The CA root, accepted only if its sha256 is the fingerprint. The first fetch is unauthenticated on purpose: the pin is the check."""
    insecure = ssl.create_default_context()
    insecure.check_hostname = False
    insecure.verify_mode = ssl.CERT_NONE
    answer = _get_json(f"{ca_url}/root/{fingerprint}", insecure)
    pem = str(answer.get("ca", "")).encode()
    try:
        certificate = x509.load_pem_x509_certificate(pem)
    except ValueError as exc:
        raise StepCAError("The CA returned no valid root certificate.") from exc
    if hashlib.sha256(certificate.public_bytes(serialization.Encoding.DER)).hexdigest() != fingerprint:
        raise StepCAError("The CA's root certificate does not match the fingerprint.")
    return pem


def verify_chain(root_pem: bytes, chain_pem: bytes) -> None:
    """Raise StepCAError unless the certificate (first in the chain) is signed through the chain's intermediates by the root."""
    try:
        root = x509.load_pem_x509_certificate(root_pem)
        certificates = x509.load_pem_x509_certificates(chain_pem)
        PolicyBuilder().store(Store([root])).build_client_verifier().verify(certificates[0], certificates[1:])
    except (ValueError, VerificationError) as exc:
        raise StepCAError(f"The certificate does not chain to the CA root: {exc}") from exc


def request_certificate(ca_url: str, fingerprint: str, token: str) -> IssuedCertificate:
    ca_url = ca_url.strip().rstrip("/")
    if not ca_url.startswith("https://") or len(ca_url) > 255:
        raise StepCAError("The CA URL must start with https://.")
    fingerprint = normalize_fingerprint(fingerprint)
    claims = token_claims(token)
    subject = claims["sub"]
    if not _NAME_RE.fullmatch(subject):
        raise StepCAError("The token's name has characters other than letters, digits, '.', '_' and '-'.")
    sans = [s for s in claims.get("sans", []) if isinstance(s, str)] if isinstance(claims.get("sans"), list) else []
    root_pem = fetch_root(ca_url, fingerprint)
    context = ssl.create_default_context(cadata=root_pem.decode())
    csr_pem, key_pem = build_csr(subject, sans)
    answer = _get_json(f"{ca_url}/1.0/sign", context, {"csr": csr_pem.decode(), "ott": token.strip()})
    chain = answer.get("certChain")
    if not isinstance(chain, list) or not chain:
        chain = [answer.get("crt", ""), answer.get("ca", "")]
    certificate_pem = ("".join(str(c).strip() + "\n" for c in chain if c)).encode()
    try:
        leaf = x509.load_pem_x509_certificate(certificate_pem)
    except ValueError as exc:
        raise StepCAError("The CA returned no valid certificate.") from exc
    key_matches = leaf.public_key().public_bytes(
        serialization.Encoding.DER, serialization.PublicFormat.SubjectPublicKeyInfo
    ) == serialization.load_pem_private_key(key_pem, None).public_key().public_bytes(
        serialization.Encoding.DER, serialization.PublicFormat.SubjectPublicKeyInfo
    )
    if not key_matches:
        raise StepCAError("The certificate the CA returned does not belong to the key made here.")
    verify_chain(root_pem, certificate_pem)
    return IssuedCertificate(
        name=subject,
        certificate_pem=certificate_pem,
        key_pem=key_pem,
        root_pem=root_pem,
        not_after=leaf.not_valid_after_utc.isoformat(),
    )
