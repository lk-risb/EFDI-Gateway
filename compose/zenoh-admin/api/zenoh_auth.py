"""Apply the mounted router-local runtime credential to admin Zenoh clients."""

import hashlib
import json
import os
import re
from pathlib import Path


_PATH = Path(os.environ.get("EFDI_LINK_SECRET_PATH", "/zenoh-config/link-credentials.json"))


def _router_requires_auth() -> bool:
    """True when the router's live config enforces usrpwd. Offering a credential to a router that does not enforce it makes it refuse the link,
    and a credential file can exist on a pod whose router never enforced it."""
    path = os.environ.get("ZENOH_CONFIG_PATH", "/zenoh-config/config.json5")
    try:
        lines = Path(path).read_text(encoding="utf-8").splitlines()
    except OSError:
        return False
    return any(re.match(r"""\s*["']?usrpwd["']?\s*:""", line) for line in lines)


def apply_zenoh_auth(config) -> None:
    if not _router_requires_auth():
        return
    try:
        credential = json.loads(_PATH.read_text(encoding="utf-8"))["local"]
        username = credential["username"]
        password = credential["password"]
        if not isinstance(username, str) or not isinstance(password, str):
            return
    except (OSError, ValueError, KeyError, TypeError):
        return
    config.insert_json5("transport/auth/usrpwd", json.dumps({
        "user": username,
        "password": hashlib.sha256(password.encode()).hexdigest(),
    }))
