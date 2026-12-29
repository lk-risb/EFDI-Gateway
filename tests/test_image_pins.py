"""Every image a Dockerfile or the compose file pulls is pinned by digest, and every acceptance test asserts something."""

import ast
import pathlib
import re
import subprocess

ROOT = pathlib.Path(__file__).resolve().parents[1]


def _tracked(pattern: str) -> list[pathlib.Path]:
    out = subprocess.run(["git", "ls-files"], cwd=ROOT, capture_output=True, text=True, check=True).stdout.split()
    return [ROOT / p for p in out if re.search(pattern, p) and (ROOT / p).is_file()]


def test_every_from_and_compose_image_has_a_digest():
    unpinned = []
    for path in _tracked(r"(^|/)Dockerfile[^/]*$"):
        stages = set()
        for number, line in enumerate(path.read_text().splitlines(), 1):
            match = re.match(r"\s*FROM\s+(?:--\S+\s+)?(\S+)(?:\s+AS\s+(\S+))?", line, re.I)
            if match:
                image, stage = match.groups()
                if image not in stages and image != "scratch" and "@sha256:" not in image:
                    unpinned.append(f"{path.relative_to(ROOT)}:{number}: {image}")
                if stage:
                    stages.add(stage)
    for path in _tracked(r"(^|/)docker-compose[^/]*\.ya?ml$"):
        for number, line in enumerate(path.read_text().splitlines(), 1):
            match = re.match(r"\s*image:\s*([^\s#]+)", line)
            if match and "@sha256:" not in match.group(1) and "${" not in match.group(1):
                unpinned.append(f"{path.relative_to(ROOT)}:{number}: {match.group(1)}")
    assert not unpinned, "images without a digest:\n" + "\n".join(unpinned)


def test_every_acceptance_test_asserts_something():
    """A test that asserts nothing passes by default; so an empty one fails here."""
    empty = []
    for path in _tracked(r"tests/test_.*acceptance.*\.py$"):
        for node in ast.walk(ast.parse(path.read_text())):
            if isinstance(node, ast.FunctionDef) and node.name.startswith("test_") and not any(isinstance(n, ast.Assert) for n in ast.walk(node)):
                empty.append(f"{path.relative_to(ROOT)}::{node.name}")
    assert not empty, "tests with no assert:\n" + "\n".join(empty)
