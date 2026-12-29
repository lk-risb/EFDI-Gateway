"""The list of a track's views is written once, in the transformer's track_views.py; the gateway's code asks view_of()."""
import pathlib
import re


def test_no_gateway_module_writes_the_list():
    compose = pathlib.Path(__file__).resolve().parents[1] / "compose"
    lists = re.compile(r"""["']sapient["'],\s*["']proto["'],\s*["']raw["']""")
    assert [str(p) for p in compose.rglob("*.py")
            if not {"generated", "node_modules", "state", ".venv", "venv"} & set(p.relative_to(compose).parts) and lists.search(p.read_text(encoding="utf-8", errors="ignore"))] == []
