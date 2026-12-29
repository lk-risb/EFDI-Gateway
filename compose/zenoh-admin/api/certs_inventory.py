"""What certificate material is installed right now, for the places in the console where it is uploaded or replaced.

Reads the PEM files the router, and this admin's own client identity use, and describes them (subject, issuer, serial, validity,
SANs, SHA-256 fingerprint) without ever returning private key bytes: a key is reported only as present, its type, and whether it belongs to the certificate.
"""

import hashlib
import os
from datetime import datetime, timezone
from pathlib import Path

from cryptography import x509
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import ec, rsa
from cryptography.x509.oid import ExtensionOID, NameOID
from fastapi import APIRouter, Depends

from .certs_bootstrap import _OWN_CERT_DIR, _ROUTER_TLS_DIR
from .deps import require_role
from .topics import _prefix

router = APIRouter(prefix="/api/certs", tags=["certs"])


def _name(value: x509.Name) -> str:
    cn = value.get_attributes_for_oid(NameOID.COMMON_NAME)
    return cn[0].value if cn else value.rfc4514_string()


def _sans(certificate: x509.Certificate) -> list[str]:
    try:
        extension = certificate.extensions.get_extension_for_oid(ExtensionOID.SUBJECT_ALTERNATIVE_NAME).value
    except x509.ExtensionNotFound:
        return []
    return [str(item.value) for item in extension]


def describe_certificate(certificate: x509.Certificate) -> dict:
    end = certificate.not_valid_after_utc
    try:
        is_ca = certificate.extensions.get_extension_for_oid(ExtensionOID.BASIC_CONSTRAINTS).value.ca
    except x509.ExtensionNotFound:
        is_ca = False
    return {
        "subject": _name(certificate.subject),
        "issuer": _name(certificate.issuer),
        "serial": format(certificate.serial_number, "x"),
        "not_before": certificate.not_valid_before_utc.isoformat(),
        "not_after": end.isoformat(),
        "days_left": round((end - datetime.now(timezone.utc)).total_seconds() / 86400, 1),
        "sans": _sans(certificate),
        "is_ca": is_ca,
        "sha256": hashlib.sha256(certificate.public_bytes(serialization.Encoding.DER)).hexdigest(),
    }


def describe_certificate_file(path: str) -> dict:
    try:
        data = Path(path).read_bytes()
    except OSError:
        return {"present": False}
    try:
        certificates = x509.load_pem_x509_certificates(data)
    except ValueError:
        return {"present": True, "error": "not a readable PEM certificate"}
    return {"present": True, "certificates": [describe_certificate(c) for c in certificates]}


def describe_key_file(path: str, certificate_path: str) -> dict:
    try:
        key = serialization.load_pem_private_key(Path(path).read_bytes(), password=None)
    except OSError:
        return {"present": False}
    except (ValueError, TypeError):
        return {"present": True, "error": "not a readable unencrypted private key"}
    kind = "RSA {}".format(key.key_size) if isinstance(key, rsa.RSAPrivateKey) else "EC {}".format(key.curve.name) if isinstance(key, ec.EllipticCurvePrivateKey) else type(key).__name__
    matches = None
    try:
        leaf = x509.load_pem_x509_certificates(Path(certificate_path).read_bytes())[0]
        der = serialization.Encoding.DER, serialization.PublicFormat.SubjectPublicKeyInfo
        matches = leaf.public_key().public_bytes(*der) == key.public_key().public_bytes(*der)
    except (OSError, ValueError, IndexError):
        pass
    return {"present": True, "type": kind, "matches_certificate": matches}


def _set(directory: str, root: str, cert: str, key: str) -> dict:
    return {
        "directory": directory,
        "ca_root": describe_certificate_file(os.path.join(directory, root)),
        "certificate": describe_certificate_file(os.path.join(directory, cert)),
        "private_key": describe_key_file(os.path.join(directory, key), os.path.join(directory, cert)),
    }


def inventory() -> dict:
    partner = os.environ.get("PARTNER_NAMESPACE", "")
    return {
        "settings": {
            "partner_namespace": partner,
            "namespace_prefix": _prefix(),
            "step_ca_url": os.environ.get("EFDI_STEP_CA_URL", ""),
            "issued_by": "step-ca" if os.environ.get("EFDI_STEP_CA_URL") else "uploaded files or the router CA",
        },
        "router": _set(_ROUTER_TLS_DIR, "ca-roots.pem", "pod-cert.pem", "pod-key.pem"),
        "client": _set(_OWN_CERT_DIR, "efdi-ca-root.pem", "{}-cert.pem".format(partner), "{}-key.pem".format(partner)),
    }


@router.get("/current")
async def current_material(_=Depends(require_role("admin", "superadmin"))):
    return inventory()
