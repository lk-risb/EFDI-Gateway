"""The console mounts the identity folder the scripts write, and the start CA's private key is in no folder a container can see."""
import posixpath
import re
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[1]


def _volume_sources():
    services = yaml.safe_load((ROOT / "compose/docker-compose.yml").read_text())["services"]
    for service in services.values():
        for volume in service.get("volumes") or []:
            yield re.sub(r"\$\{(\w+)[^}]*\}", r"$\1", volume).split(":")[0].rstrip("/")


def test_the_console_and_the_scripts_name_the_same_identity_folder():
    assert "$BUNDLE_DIR/identity" in set(_volume_sources())
    assert 'mkdir -p "$BUNDLE_DIR/identity"' in (ROOT / "scripts/install.sh").read_text()
    assert 'CERT_DIR="${BUNDLE_ROOT}/identity"' in (ROOT / "scripts/gen-certs.sh").read_text()


def test_a_path_of_one_side_never_reaches_the_other():
    """The same folder has two paths, one on the host and one in the console. One setting for both gave the renewer /certs/efdi, which no host
    has, so it ended at once and the certificate was never renewed; the installer gave the console a host path."""
    console = yaml.safe_load((ROOT / "compose/docker-compose.yml").read_text())["services"]["zenoh-admin"]["environment"]
    assert "EFDI_CERT_DIR=/certs/efdi" in console
    assert 'export EFDI_CERT_DIR="$BUNDLE_DIR/identity"' in (ROOT / "scripts/start.sh").read_text()
    assert "EFDI_CERT_DIR=" not in (ROOT / "scripts/install.sh").read_text()


def test_no_mounted_folder_holds_the_ca_key():
    for script in ("scripts/install.sh", "scripts/gen-certs.sh"):
        found = re.search(r'^\s*CA_KEY="([^"]+efdi-ca-root-key\.pem)"', (ROOT / script).read_text(), re.M)
        key = found.group(1).replace("${BUNDLE_ROOT}", "$BUNDLE_DIR")
        parents = {key}
        while "/" in key:
            key = posixpath.dirname(key)
            parents.add(key)
        assert not parents & set(_volume_sources()), f"{script} puts the CA key where a container mounts it"


def test_the_router_stops_at_once():
    """zenohd ignores the stop signal as process 1: Docker then waits 10 s and kills it, an outage at every restart. With init it is not process 1."""
    assert yaml.safe_load((ROOT / "compose/docker-compose.yml").read_text())["services"]["zenoh-router"].get("init") is True
