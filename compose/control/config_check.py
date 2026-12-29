#!/usr/bin/env python3
"""config_check.py — check compose/.env before anything starts, so a wrong value fails with a clear line instead of misbehaving later.

  python3 compose/control/config_check.py [path/to/.env]     exit 1 when a value is invalid, 0 otherwise (empty values mean "not set")

Rules follow the key's name: *_PORT is a port, *_LAT/*_LON are coordinates, *_S/*_MS/*_SECONDS are non-negative numbers, *_PCT is 0..100,
*_BIND is an address, flags (ends in _ENABLED, _TLS, _PASSIVE, _ALLOW_ANY, ...) are 0 or 1, *_ENDPOINTS holding a list is valid JSON,
NTFY_URL follows the ntfy safety rules. Unknown keys are not judged.
"""

from __future__ import annotations

import ipaddress
import json
import re
import sys

FLAG = re.compile(r"(_ENABLED|_TLS|_PASSIVE|_ALLOW_ANY|_ALLOW_HTTP|_ALLOW_PUBLIC)$|^(ROUTER_WATCHDOG|EFDI_RECOVER_RAW|EFDI_INSTALL_UNATTENDED|EFDI_NONINTERACTIVE)$")


def parse(text: str) -> dict[str, str]:
    values = {}
    for line in text.splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, _, rest = line.partition("=")
        rest = rest.strip()
        if rest[:1] in "'\"" and rest[:1]:
            end = rest.find(rest[0], 1)
            rest = rest[1:end] if end > 0 else rest[1:]
        else:
            rest = "" if rest.startswith("#") else re.split(r"\s+#", rest, maxsplit=1)[0].strip()
        values[key.strip()] = rest
    return values


def _number(value: str) -> float:
    return float(value)


def check_one(key: str, value: str) -> str | None:
    if value == "":
        return None
    try:
        if key == "NTFY_URL":
            sys.path.insert(0, __file__.rsplit("/", 1)[0])
            from ntfy_alerts import validate_url
            validate_url(value, allow_public=True, allow_http=True)    # the service itself applies the public/http rules from the other flags
        elif key == "ZENOH_ADMIN_SECRET_KEY":
            if len(value) < 32:                      # signs every login token (HS256); the installer makes 64 hex characters
                return "too short (use `openssl rand -hex 32`)"
        elif FLAG.search(key):
            if value not in ("0", "1"):
                return "must be 0 or 1"
        elif key.endswith("_PORT"):
            if not 1 <= int(value) <= 65535:
                return "must be a port from 1 to 65535"
        elif key.endswith("_LAT"):
            if not -90 <= _number(value) <= 90:
                return "latitude must be between -90 and 90"
        elif key.endswith("_LON"):
            if not -180 <= _number(value) <= 180:
                return "longitude must be between -180 and 180"
        elif key.endswith("_PCT"):
            if not 0 <= _number(value) <= 100:
                return "must be between 0 and 100"
        elif re.search(r"_(S|MS|SECONDS)$", key):
            if _number(value) < 0:
                return "must not be negative"
        elif key.endswith("_BIND"):
            ipaddress.ip_address(value)
        elif key.endswith("_ENDPOINTS") and value.startswith("["):
            if not isinstance(json.loads(value), list):
                return "must be a JSON list"
    except ValueError as exc:
        return "invalid ({})".format(str(exc)[:80])
    return None


def check(values: dict[str, str]) -> list[str]:
    out = []
    for k, v in values.items():
        problem = check_one(k, v)
        if problem:
            secret = "TOKEN" in k or "KEY" in k or "PASSWORD" in k or "SECRET" in k
            out.append("{}: invalid value".format(k) if secret else "{}={!r}: {}".format(k, v, problem))
    return out


def main() -> int:
    path = sys.argv[1] if len(sys.argv) > 1 else "compose/.env"
    try:
        values = parse(open(path, encoding="utf-8").read())
    except OSError as exc:
        print("config check: cannot read {}: {}".format(path, exc))
        return 0
    problems = check(values)
    for line in problems:
        print("config check: " + line)
    if problems:
        print("config check: {} value(s) to fix in {}".format(len(problems), path))
    return 1 if problems else 0


if __name__ == "__main__":
    sys.exit(main())
