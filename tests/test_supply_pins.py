"""What is fetched from outside is pinned, and a repository token goes only where it belongs."""
import re
from pathlib import Path

import pytest
import yaml

ROOT = Path(__file__).resolve().parents[1]
DOCKER_APT_SHA256 = "1500c1f56fa9e26b9b8f42452a553675796ade0807cdce11975eb98170b3a570"


def test_the_docker_signing_key_is_pinned():
    tasks = yaml.safe_load((ROOT / "ansible/roles/docker/tasks/main.yml").read_text())
    assert tasks[0]["ansible.builtin.get_url"]["checksum"] == "sha256:" + DOCKER_APT_SHA256
    install = (ROOT / "scripts/install.sh").read_text()
    assert DOCKER_APT_SHA256 in install and "sha256sum -c" in install
    assert "gpg\" -o /etc/apt/keyrings/docker.asc" not in install          # never straight into the keyring


@pytest.mark.parametrize("tasks, url", [("ansible/roles/efdi_gateway/tasks/checkout.yml", "efdi_repo_url"),
                                        ("ansible/roles/control_node/tasks/main.yml", "control_edge_repo_url")])
def test_the_repository_token_is_optional_and_host_bound(tasks, url):
    env = next(t["environment"] for t in yaml.safe_load((ROOT / tasks).read_text()) if "ansible.builtin.git" in t)
    assert "vault_forgejo_token | default('') | length > 0" in env["GIT_CONFIG_COUNT"] and "!= 'github.com'" in env["GIT_CONFIG_COUNT"]
    assert env["GIT_CONFIG_KEY_0"] == "http.https://{{ %s | urlsplit('netloc') }}/.extraheader" % url
    assert "vault_forgejo_token | default('')" in env["GIT_CONFIG_VALUE_0"]


def test_every_workflow_action_is_pinned_and_read_only():
    for path in (ROOT / ".github/workflows").glob("*.yml"):
        text = path.read_text()
        for use in re.findall(r"uses: (\S+)", text):
            assert re.fullmatch(r"[\w./-]+@[0-9a-f]{40}", use), (path.name, use)
        assert yaml.safe_load(text)["permissions"] == {"contents": "read"}, path.name
        assert text.count("actions/checkout@") == text.count("persist-credentials: false"), path.name
