"""Tells the operator that a new release is out. It only looks: installing stays a person's decision on the Gateways page, and the signature is checked then.

Once a day the host control agent asks the git servers for their newest version tag (`git ls-remote`; nothing about this gateway is sent) and writes
`release-news.json`. The Gateways page shows it and ntfy_alerts.py sends one message for each release.

Where it asks: the server this checkout was cloned from (`origin`), for this repository and the ones beside it (EFDI-Edge, EFDI-Inter). So a gateway
installed from your own server asks that one. RELEASE_SOURCES names other places (`<name>=<https or ssh address>`, comma-separated); `off` asks nobody.
A server that cannot be reached, or that wants a login, is shown as not checked and is no alarm: a gateway without the internet is normal.
"""
from __future__ import annotations

import json
import os
import re
import subprocess
import time
from pathlib import Path

CHECK_S = 24 * 3600
PROTOCOLS = "https:ssh"             # GIT_ALLOW_PROTOCOL: an `ext::` address would start a program
BESIDE = ("EFDI-Edge", "EFDI-Inter")
_VERSION = re.compile(r"v(\d{1,6})\.(\d{1,6})\.(\d{1,6})")
_NAME = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]{0,63}")


def version(tag: str) -> tuple[int, ...]:
    """(1, 2, 3) of v1.2.3 or of `git describe`'s v1.2.3-4-gabcdef; () when it is no release (a commit, a test version)."""
    match = _VERSION.fullmatch(re.sub(r"-\d+-g[0-9a-f]+$", "", tag))
    return tuple(map(int, match.groups())) if match else ()


def _git(root: Path, *args: str) -> str:
    done = subprocess.run(["git", "-c", "credential.helper=", *args], cwd=root, capture_output=True, text=True, timeout=30, stdin=subprocess.DEVNULL,
                          env={**os.environ, "GIT_ALLOW_PROTOCOL": PROTOCOLS, "GIT_TERMINAL_PROMPT": "0", "GIT_ASKPASS": "true", "GIT_SSH_COMMAND": "ssh -o BatchMode=yes"})
    if done.returncode:
        raise OSError("no answer, or it wants a login")         # never git's own text: it can hold the address with a password
    return done.stdout


def sources(setting: str, folder: str, own: str) -> dict[str, str]:
    if setting:
        pairs = (entry.partition("=") for entry in setting.split(",") if "=" in entry)
        return {name.strip(): url.strip() for name, _, url in pairs if _NAME.fullmatch(name.strip())}
    return {name: "{}/{}".format(folder, name) for name in dict.fromkeys((own, *BESIDE))}


def news(state_dir: Path) -> dict:
    try:
        found = json.loads((state_dir / "release-news.json").read_text(encoding="utf-8"))
        return found if isinstance(found.get("repositories"), list) else {"at": 0, "repositories": []}
    except (OSError, ValueError, AttributeError):
        return {"at": 0, "repositories": []}


def check(root: Path, state_dir: Path, setting: str = "") -> None:
    """`setting`: RELEASE_SOURCES."""
    known = {row["name"]: row["newest"] for row in news(state_dir)["repositories"]}
    try:
        folder, _, own = _git(root, "remote", "get-url", "origin").strip().removesuffix("/").removesuffix(".git").rpartition("/")
        installed = _git(root, "describe", "--tags", "--always").strip()
    except (OSError, subprocess.SubprocessError):
        return                      # not a git checkout
    rows = []
    for name, url in sources(setting, folder, own).items():
        row = {"name": name, "newest": known.get(name, ""), "installed": installed if name == own else "", "error": ""}
        try:
            listing = _git(root, "ls-remote", "--tags", "--refs", "--", url)
            tags = [line.rpartition("refs/tags/")[2] for line in listing.splitlines()]
            row["newest"] = max(filter(version, tags), key=version, default="")
        except (OSError, subprocess.SubprocessError) as exc:
            row["error"] = "not checked: {}".format(exc if type(exc) is OSError else "no answer")
        rows.append(row)
    path = state_dir / "release-news.json"
    path.with_suffix(".tmp").write_text(json.dumps({"at": int(time.time()), "repositories": rows}), encoding="utf-8")
    path.with_suffix(".tmp").replace(path)
