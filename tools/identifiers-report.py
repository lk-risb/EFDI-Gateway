#!/usr/bin/env python3
"""Report real-looking identifiers in tracked files, before any public handoff. Report only: it never fails.

Prints `file:line: class` (never the value) and a count per class, like a leak gate would. Placeholders that are fine in a public file:
RFC 5737 addresses (192.0.2.0/24, 198.51.100.0/24, 203.0.113.0/24), 100.127.0.0/16 for a mesh, example.org / example.com, `zagros`.
Classes: lan-ip, mesh-ip (100.64.0.0/10), public-ip, internal-domain (the suffixes in EFDI_INTERNAL_DOMAINS, comma separated, e.g. "corp,lab.example";
unset = no domain check: the site's own names are not written into the tool), email.
Usage: tools/identifiers-report.py [--by-file] [path ...]   (default: every tracked file)
"""

import collections
import ipaddress
import re
import os
import subprocess
import sys

IP = re.compile(r"(?<![\w.])(\d{1,3}(?:\.\d{1,3}){3})(?![\w.]*\d)")
_SUFFIXES = [re.escape(d.strip().strip(".")) for d in os.environ.get("EFDI_INTERNAL_DOMAINS", "").split(",") if d.strip().strip(".")]
DOMAIN = re.compile(r"\b[\w-]+(?:\.[\w-]+)*\.(?:" + "|".join(_SUFFIXES) + r")\b", re.I) if _SUFFIXES else None
EMAIL = re.compile(r"\b[\w.+-]+@(?!example\.(?:org|com)\b)[\w-]+(?:\.[\w-]+)+\b")
OK_NETS = [ipaddress.ip_network(n) for n in ("192.0.2.0/24", "198.51.100.0/24", "203.0.113.0/24", "100.127.0.0/16", "127.0.0.0/8", "0.0.0.0/8", "224.0.0.0/3")]
LAN = [ipaddress.ip_network(n) for n in ("10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16")]
MESH = ipaddress.ip_network("100.64.0.0/10")
SKIP = re.compile(r"(\.(png|jpg|svg|ico|pdf|woff2?|lock|cbor|bin)$|pnpm-lock|node_modules/)")


def classify(text: str):
    for raw in IP.findall(text):
        try:
            ip = ipaddress.ip_address(raw)
        except ValueError:
            continue                                   # a version number such as 1.2.3.4567
        if any(ip in net for net in OK_NETS):
            continue
        yield "lan-ip" if any(ip in net for net in LAN) else "mesh-ip" if ip in MESH else "public-ip"
    if DOMAIN and DOMAIN.search(text):
        yield "internal-domain"
    if EMAIL.search(text):
        yield "email"


def main(argv):
    by_file = "--by-file" in argv
    paths = [a for a in argv if not a.startswith("--")] or subprocess.run(["git", "ls-files"], capture_output=True, text=True, check=True).stdout.split()
    totals, per_file = collections.Counter(), collections.Counter()
    for path in paths:
        if SKIP.search(path):
            continue
        try:
            lines = open(path, encoding="utf-8").read().splitlines()
        except (OSError, UnicodeDecodeError):
            continue
        for number, line in enumerate(lines, 1):
            for kind in set(classify(line)):
                totals[kind] += 1
                per_file[path] += 1
                if not by_file:
                    print(f"{path}:{number}: {kind}")
    if by_file:
        for path, count in per_file.most_common(25):
            print(f"{count:5d}  {path}")
    print("\n" + ", ".join(f"{kind} {count}" for kind, count in sorted(totals.items())) + f"  ({len(per_file)} files)")


if __name__ == "__main__":
    main(sys.argv[1:])
