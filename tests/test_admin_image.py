"""The console image takes the modules it shares with the gateway's services from where they are, not from copies in api/."""
import ast
import os
import pathlib
import re
import sys

ROOT = pathlib.Path(__file__).resolve().parents[1]
API = ROOT / "compose/zenoh-admin/api"
sys.path.insert(0, str(API.parent))
for _name in ("ZENOH_ADMIN_DB_USER", "ZENOH_ADMIN_DB_PASSWORD", "ZENOH_ADMIN_SECRET_KEY"):
    os.environ.setdefault(_name, "test-value-only-0123456789abcdef0123")
DOCKERFILE = (ROOT / "compose/zenoh-admin/Dockerfile").read_text(encoding="utf-8")
SOURCES = {"transformer": ROOT / "transformer/protocols", "gateway": ROOT / "compose/protocols"}      # the build contexts of docker-compose.yml


def _shared_imports(path: pathlib.Path) -> set[str]:
    found = set()
    for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
        names = [f"{node.module}.{a.name}" for a in node.names] if isinstance(node, ast.ImportFrom) and node.module and not node.level else \
                [a.name for a in node.names] if isinstance(node, ast.Import) else []
        for name in names:
            parts = name.split(".")
            while parts and parts[0] == "protocols":
                rel = pathlib.Path(*parts[1:]).with_suffix(".py") if parts[1:] else pathlib.Path("__init__.py")
                if any((top / rel).is_file() for top in SOURCES.values()):
                    found.add(str(rel))
                    break
                parts.pop()
    return found


def test_every_shared_module_the_console_imports_is_in_the_image():
    copied = set()
    for context, files in re.findall(r"^COPY --from=(transformer|gateway) (.+) \S+$", DOCKERFILE, re.M):
        for name in files.split():
            assert (SOURCES[context] / name).is_file(), name
            copied.add(name)
    needed, todo = set(), set().union(*(_shared_imports(p) for p in API.glob("*.py")))
    while todo:                                                     # and what those import in turn
        name = todo.pop()
        needed.add(name)
        source = next(top / name for top in SOURCES.values() if (top / name).is_file())
        todo |= _shared_imports(source) - needed
    assert needed, "the console uses the shared modules"
    assert needed | {"__init__.py"} == copied


def test_the_program_of_the_image_knows_its_version_too():
    """The gateways' table said "unknown": only the build of the page got the version, and api/gateway_sync.py reads it when it runs."""
    runtime = DOCKERFILE[DOCKERFILE.index(" AS runtime"):]
    assert re.search(r"^ARG APP_VERSION\b", runtime, re.M) and re.search(r"^ENV APP_VERSION=\$\{APP_VERSION\}$", runtime, re.M)


def test_the_console_holds_no_copy_of_a_shared_module():
    assert not (API / "feed_lease.py").exists()


def test_the_build_gets_only_the_folders_it_copies_from():
    import yaml
    build = yaml.safe_load((ROOT / "compose/docker-compose.yml").read_text(encoding="utf-8"))["services"]["zenoh-admin"]["build"]
    assert build["additional_contexts"] == {"transformer": "../transformer/protocols", "gateway": "./protocols"}, "never a folder that holds .env, state or certificates"
