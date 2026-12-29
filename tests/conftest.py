"""Generate the protobuf bindings on first use: they are not committed, and a fresh checkout otherwise fails to
collect every test that imports them. The transformer (top-level transformer/, the program shared with partners) is put on the path the
way scripts/start.sh does, with the gateway's fusion checks as its checks module."""

import os
import pathlib
import subprocess
import sys
import tempfile

ROOT = pathlib.Path(__file__).resolve().parents[1]
for _sub in ("transformer/control", "transformer"):
    if str(ROOT / _sub) not in sys.path:
        sys.path.insert(0, str(ROOT / _sub))
os.environ.setdefault("EFDI_STATS_DIR", os.path.join(tempfile.gettempdir(), "efdi-test-stats"))
# Modules read the namespace when they load: set here, or the first test file that sets it splits the modules between two roots.
os.environ.setdefault("PARTNER_NAMESPACE", "hq")
for _name in ("ZENOH_ADMIN_DB_USER", "ZENOH_ADMIN_DB_PASSWORD", "ZENOH_ADMIN_SECRET_KEY"):
    os.environ.setdefault(_name, "test-secret")
os.environ.setdefault("TRANSLATOR_CHECKS_MODULE", "protocols.vendors.random.fusion_checks")
# Many tests import a module by its bare name after putting its compose/ folder on the path; the shared modules now live in transformer/.
# Appended last, so a gateway module of the same name (compose/control/gateway.py) still wins.
for _sub in ("layers/vendors/tak", "layers/vendors/sitaware", "protocols/vendors/random", "protocols/vendors/asterix", "protocols/vendors/tak",
             "protocols/vendors/sitaware", "protocols/vendors/nffi", "protocols/vendors/sapient", "protocols/vendors/stanag", "protocols/vendors/aartos"):
    if str(ROOT / "transformer" / _sub) not in sys.path:
        sys.path.append(str(ROOT / "transformer" / _sub))
# So that every test file also passes when it runs alone.
for _sub in ("compose/zenoh-admin", "compose", "compose/control", "compose/generated"):
    if str(ROOT / _sub) not in sys.path:
        sys.path.append(str(ROOT / _sub))


def pytest_configure(config):
    if not (ROOT / "compose" / "generated").exists():
        subprocess.run(["bash", str(ROOT / "scripts" / "generate-protobuf.sh")], check=False, capture_output=True)
