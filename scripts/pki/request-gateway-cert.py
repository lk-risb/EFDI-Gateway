#!/usr/bin/env python3
"""Give THIS gateway its certificate through its own WebUI API (what the Certificates page does): from the step-ca with a one-time token, or from files.

Called by install.sh after the stack is up; it can also be run by hand on the gateway:
    EFDI_ADMIN_USER=... EFDI_ADMIN_PASS=... EFDI_STEP_TOKEN=... python3 scripts/pki/request-gateway-cert.py <ca-url> <root-fingerprint> <name> [namespace-prefix]
    EFDI_ADMIN_USER=... EFDI_ADMIN_PASS=... python3 scripts/pki/request-gateway-cert.py --files <folder> <name> [namespace-prefix]

With --files the folder holds efdi-ca-root.pem, <name>-cert.pem and <name>-key.pem (scripts/pki/own-certificate.sh makes them).
The token comes from scripts/pki/new-token.sh, made on the CA machine by the holder of the provisioner password; it is never made here. Everything
secret is read from the environment (not the command line, so it is not in the process list) and is never printed. The key is made by the
gateway and never leaves it. The WebUI container recreates itself after the certificate is installed, so a dropped connection at that
moment is expected; the script then waits for the console to answer again. Exit 0 = installed, 1 = refused or failed (the WebUI page
is the fallback), 2 = bad usage.
"""
import json
import os
import pathlib
import secrets
import ssl
import sys
import time
import urllib.error
import urllib.parse
import urllib.request

BASE = os.environ.get("EFDI_CONSOLE_URL", "https://127.0.0.1").rstrip("/")
CTX = ssl.create_default_context()
if BASE.startswith("https://127.0.0.1") or BASE.startswith("https://localhost"):
    CTX.check_hostname = False                      # the console's own self-signed bootstrap certificate, on this machine only
    CTX.verify_mode = ssl.CERT_NONE


def call(path, *, data=None, headers=None, timeout=120):
    req = urllib.request.Request(BASE + path, data=data, headers=headers or {}, method="POST" if data is not None else "GET")
    with urllib.request.urlopen(req, timeout=timeout, context=CTX) as r:
        return r.status, r.read()


def upload(fields, files):
    """The body of a form with files, and its content type."""
    boundary = secrets.token_hex(16)
    parts = [(f'name="{name}"', value.encode()) for name, value in fields.items()] + [(f'name="{name}"; filename="{name}.pem"', data) for name, data in files.items()]
    body = b"".join(f"--{boundary}\r\nContent-Disposition: form-data; {head}\r\n\r\n".encode() + data + b"\r\n" for head, data in parts)
    return body + f"--{boundary}--\r\n".encode(), f"multipart/form-data; boundary={boundary}"


def main(argv):
    if len(argv) not in (3, 4):
        print(__doc__.split("\n\n")[1], file=sys.stderr)
        return 2
    ca_url, fingerprint, name = argv[:3]
    prefix = argv[3] if len(argv) == 4 else "EFDI"
    user, password, token = (os.environ.get(k, "") for k in ("EFDI_ADMIN_USER", "EFDI_ADMIN_PASS", "EFDI_STEP_TOKEN"))
    from_files = ca_url == "--files"
    if not (user and password and (token or from_files)):
        print("EFDI_ADMIN_USER, EFDI_ADMIN_PASS and, for a step-ca, EFDI_STEP_TOKEN must be set", file=sys.stderr)
        return 2
    if from_files:
        folder = pathlib.Path(fingerprint)
        path = "/api/certs/bootstrap"
        form, kind = upload({"partner_namespace": name, "namespace_prefix": prefix},
                            {"ca_root": (folder / "efdi-ca-root.pem").read_bytes(), "certificate": (folder / f"{name}-cert.pem").read_bytes(),
                             "private_key": (folder / f"{name}-key.pem").read_bytes()})
    else:
        path, kind = "/api/certs/step-ca", "application/x-www-form-urlencoded"
        form = urllib.parse.urlencode({"ca_url": ca_url, "fingerprint": fingerprint, "token": token, "partner_namespace": name, "namespace_prefix": prefix}).encode()
    try:
        _, body = call("/auth/login", data=json.dumps({"username": user, "password": password}).encode(), headers={"Content-Type": "application/json"})
        bearer = json.loads(body)["access_token"]
    except (urllib.error.URLError, KeyError, ValueError) as exc:
        print(f"could not sign in to the console: {type(exc).__name__}", file=sys.stderr)
        return 1
    try:
        call(path, data=form, headers={"Authorization": f"Bearer {bearer}", "Content-Type": kind})
    except urllib.error.HTTPError as exc:                                  # the API's own reason (it never contains the token)
        try:
            detail = json.loads(exc.read()).get("detail", "")
        except Exception:                                                  # noqa: BLE001
            detail = ""
        print(f"the console refused the certificate request ({exc.code}): {detail}", file=sys.stderr)
        return 1
    except (urllib.error.URLError, ConnectionError, TimeoutError, OSError):
        pass                                                               # the console recreates itself right after installing the identity
    for _ in range(60):
        time.sleep(float(os.environ.get("EFDI_POLL_S", "2")))
        try:
            if call("/auth/oidc/config", timeout=5)[0] == 200:
                print(f"certificate for {name} installed; the console answers again")
                return 0
        except Exception:                                                  # noqa: BLE001
            continue
    print("the console did not come back within 2 minutes; check: docker compose ps", file=sys.stderr)
    return 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
