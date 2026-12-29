#!/usr/bin/env python3
"""Ansible inventory for the fleet, from this machine's NetBird peer list (`netbird status --json`).

Writes YAML: group `edges` for peers whose name ends in -edge and group `inter` for -inter, `ansible_host` = the NetBird address. Peers that are not
connected are listed too (`efdi_connected: false`) so a run can show them as unreachable instead of silently leaving them out. Read only: it changes nothing.

  efdi-inventory > /opt/efdi-ansible/inventory/fleet.yml
  efdi-inventory --connected-only
  efdi-inventory --input saved-status.json      (for a test or a saved copy)
"""

import argparse
import json
import subprocess
import sys


def peers(status: dict) -> list[dict]:
    details = (status.get("peers") or {}).get("details") or []
    return [p for p in details if isinstance(p, dict) and p.get("fqdn") and p.get("netbirdIp")]


def build(status: dict, connected_only: bool = False) -> dict:
    groups: dict[str, dict] = {"edges": {}, "inter": {}}
    for peer in sorted(peers(status), key=lambda p: p["fqdn"]):
        name = peer["fqdn"].split(".", 1)[0]
        lowered = name.lower()
        group = "edges" if lowered.endswith("-edge") else "inter" if lowered.endswith("-inter") else None
        if group is None:
            continue
        connected = str(peer.get("status", "")).lower() == "connected"
        if connected_only and not connected:
            continue
        groups[group][name] = {"ansible_host": peer["netbirdIp"], "efdi_connected": connected}
    return {"all": {"children": {g: {"hosts": hosts} for g, hosts in groups.items() if hosts}}}


def dump_yaml(data, indent: int = 0) -> str:
    pad = "  " * indent
    out = []
    for key, value in data.items():
        if isinstance(value, dict):
            out.append("{}{}:".format(pad, key))
            out.append(dump_yaml(value, indent + 1))
        else:
            out.append("{}{}: {}".format(pad, key, json.dumps(value) if isinstance(value, str) else str(value).lower() if isinstance(value, bool) else value))
    return "\n".join(line for line in out if line != "")


def main(argv: list[str]) -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--input", help="a saved `netbird status --json` file instead of running netbird")
    parser.add_argument("--connected-only", action="store_true")
    args = parser.parse_args(argv)
    if args.input:
        with open(args.input, encoding="utf-8") as handle:
            status = json.load(handle)
    else:
        result = subprocess.run(["netbird", "status", "--json"], capture_output=True, text=True, timeout=30, check=False)
        if result.returncode != 0:
            print("netbird status failed: {}".format(result.stderr.strip()[:200]), file=sys.stderr)
            return 1
        status = json.loads(result.stdout)
    print(dump_yaml(build(status, args.connected_only)))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
