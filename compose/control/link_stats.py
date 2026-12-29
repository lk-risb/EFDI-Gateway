"""Per-connection byte counters for the Zenoh links of this host, read from the kernel with `ss -tin` (no packet capture, nothing is stored).

The gateway's router terminates every link of its own: each edge router that dialled in, and each upstream router it dialled. The kernel keeps
bytes sent and received per TCP connection, which is what the topology needs to show the traffic of one link (TLS and framing included, so it is
a little more than the payload). QUIC (UDP) links have no such counter and are simply absent.

`parse(text)` turns `ss -tinH state established ...` output into [{"local": [ip, port], "remote": [ip, port], "bytes_sent", "bytes_received"}].
"""

from __future__ import annotations

import os
import re
import subprocess

PORTS = tuple(int(p) for p in os.environ.get("ZENOH_LINK_PORTS", "7447,7448").split(",") if p.strip().isdigit())
_CONN = re.compile(r"^\s*(?:ESTAB\s+)?\d+\s+\d+\s+(\S+):(\d+)\s+(\S+):(\d+)\s*$")
_SENT = re.compile(r"\bbytes_sent:(\d+)")
_RECEIVED = re.compile(r"\bbytes_received:(\d+)")


def _ip(text: str) -> str:
    text = text.strip("[]")
    return text[7:] if text.lower().startswith("::ffff:") else text


def parse(text: str) -> list[dict]:
    out: list[dict] = []
    current: dict | None = None
    for line in text.splitlines():
        match = _CONN.match(line)
        if match:
            current = {"local": [_ip(match.group(1)), int(match.group(2))], "remote": [_ip(match.group(3)), int(match.group(4))], "bytes_sent": 0, "bytes_received": 0}
            out.append(current)
        elif current is not None:
            sent, received = _SENT.search(line), _RECEIVED.search(line)
            if sent:
                current["bytes_sent"] = int(sent.group(1))
            if received:
                current["bytes_received"] = int(received.group(1))
    return out


def read(ports: tuple[int, ...] = PORTS) -> dict:
    """{"ok", "available", "links"}; `available` is False when `ss` is missing or fails, so the caller can say "no counters" instead of showing zeros."""
    if not ports:
        return {"ok": True, "available": False, "links": []}
    expression = "( " + " or ".join(f"sport = :{p} or dport = :{p}" for p in ports) + " )"
    try:
        result = subprocess.run(["ss", "-tinH", "state", "established", expression], capture_output=True, text=True, timeout=5, check=False, stdin=subprocess.DEVNULL)
    except (OSError, subprocess.TimeoutExpired):
        return {"ok": True, "available": False, "links": []}
    if result.returncode != 0:
        return {"ok": True, "available": False, "links": []}
    return {"ok": True, "available": True, "links": parse(result.stdout)[:512]}
