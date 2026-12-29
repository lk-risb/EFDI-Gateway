#!/usr/bin/env python3
"""What a gateway is connected to, and whether it has a real certificate. Prints JSON with names and counts only: an address here can be a password.
usage (as root, with the gateway's own Python for json5): compose/venv/bin/python gateway_state.py <checkout>"""
import json
import pathlib
import subprocess
import sys

import json5

ROWS = (("tak", "tak-servers.json", "TAK server rows"), ("sitaware", "sitaware-egress-targets.json", "SitaWare output rows"),
        ("sitaware", "sitaware-nvg-import.json", "SitaWare imports"))


def load(path: pathlib.Path, empty):
    try:
        text = path.read_text(encoding="utf-8")
    except FileNotFoundError:
        return empty
    return json5.loads(text)


def count(rows) -> int:
    return len(rows) if isinstance(rows, list) else sum(len(v) for v in rows.values() if isinstance(v, list))


def certificate(path: pathlib.Path) -> str:
    def openssl(*args):
        return subprocess.run(["openssl", "x509", "-in", str(path), "-noout", *args], capture_output=True, text=True)
    issuer = openssl("-issuer")
    if issuer.returncode:
        return "missing"
    if "EFDI-Bootstrap" in issuer.stdout:          # the identity install.sh makes so that the containers can start
        return "bootstrap"
    return "expired" if openssl("-checkend", "0").returncode else "ok"


def look(repo: pathlib.Path) -> dict:
    env = dict(line.split("=", 1) for line in (repo / "compose/.env").read_text(encoding="utf-8").splitlines() if "=" in line and not line.startswith("#"))
    state = pathlib.Path(env["POD_STATE_DIR"])
    zenoh = state / "zenoh"
    connected = []
    endpoints = (load(zenoh / "config.json5", {}).get("connect") or {}).get("endpoints") or []
    swarm = [e for e in endpoints if "#root_ca_certificate" in e]
    peers = [e for e in endpoints if "#efdi_gateway_peer=" in e]
    for kind, number, what in (("fabric", len(endpoints) - len(swarm) - len(peers), "fabric routers dialled"), ("swarm", len(swarm), "swarm routers dialled"),
                               ("peers", len(peers), "gateway peers dialled")):
        if number:
            connected.append(f"{kind}: {number} {what}")
    members = load(zenoh / "gateway-sync.json", {}).get("members") or []
    if len(members) > 1:
        connected.append(f"sync: Gateway Sync with {len(members)} members")
    for kind, name, what in ROWS:
        number = count(load(zenoh / name, []))
        if number:
            connected.append(f"{kind}: {number} {what}")
    for kind, key in (("tak", "TAK_HOST"), ("sitaware", "SITAWARE_URL")):
        if env.get(key, "").strip():
            connected.append(f"{kind}: {key} is set in compose/.env")
    identity = pathlib.Path(env.get("BUNDLE_DIR") or state / "certs") / "identity"
    return {"certificate": certificate(identity / f"{env.get('PARTNER_NAMESPACE', '')}-cert.pem"), "connected": connected}


if __name__ == "__main__":
    print(json.dumps(look(pathlib.Path(sys.argv[1]))))
