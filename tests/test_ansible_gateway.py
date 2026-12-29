"""The gateway playbook: an installed gateway is left as it is, no secret on a command line, install only, and code from the workstation."""
import re
import hashlib
import importlib.util
import json
import os
import pathlib
import shutil
import stat
import subprocess
from datetime import datetime, timedelta, timezone

import pytest
import yaml
from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.x509.oid import NameOID

ROOT = pathlib.Path(__file__).resolve().parents[1]
ROLES = ROOT / "ansible/roles"
GATEWAY = ROLES / "efdi_gateway"
# The docker and netbird roles are the same files here and in EFDI-Edge: change both repositories and both tests together.
SHARED_ROLES = {"docker": "be95395deab8d7ac9f928fa4c62500a9164a010f286abbe8b3877d5095daec75", "netbird": "c7372ae691a44f53831e6127ee48db1fee6363c7a55c5f1b7285a7e7bf4945f0"}


@pytest.mark.parametrize("role", SHARED_ROLES)
def test_the_shared_roles_are_the_ones_edge_has(role):
    assert hashlib.sha256((ROLES / role / "tasks/main.yml").read_bytes()).hexdigest() == SHARED_ROLES[role]


def git(where, *args):
    return subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=t@example.org", "-c", "protocol.file.allow=always", "-C", str(where), *args],
                          check=True, capture_output=True, text=True).stdout.strip()


def repository(path, name):
    path.mkdir()
    git(path, "init", "-q", "-b", "main")
    (path / name).write_text("1\n")
    git(path, "add", "-A")
    git(path, "commit", "-qm", "one")


# ── an installed gateway ──

def ansible_playbook():
    return os.environ.get("ANSIBLE_PLAYBOOK") or shutil.which("ansible-playbook")


@pytest.mark.skipif(not ansible_playbook(), reason="ansible-core is not installed")
def test_a_run_does_not_move_the_code_or_the_state_folder_of_an_installed_gateway(tmp_path):
    origin, installed = tmp_path / "origin", tmp_path / "gateway"
    repository(origin, "program")
    git(tmp_path, "clone", "-q", str(origin), str(installed))
    (origin / "program").write_text("2\n")
    git(origin, "commit", "-qam", "two")
    (installed / "compose").mkdir()
    (installed / "compose/.env").write_text("PARTNER_NAMESPACE=gateway1\n")
    state = installed / "state"
    state.mkdir()
    state.chmod(0o775)
    before = git(installed, "rev-parse", "HEAD")
    play = tmp_path / "play.yml"
    play.write_text(yaml.safe_dump([{"hosts": "localhost", "gather_facts": False, "roles": ["efdi_gateway"], "vars": {
        "efdi_repo_dir": str(installed), "efdi_state_dir": str(state), "efdi_repo_url": str(origin), "efdi_repo_version": "main",
        "efdi_code_from": "repository", "efdi_reinstall": False, "efdi_install_mode": "testing", "efdi_namespace_prefix": "xx/org",
        "ansible_user": os.environ.get("USER", "root"), "ansible_become": False}}]))
    (tmp_path / "ansible.cfg").write_text("[defaults]\n")
    done = subprocess.run([ansible_playbook(), "-i", "localhost,", "-c", "local", str(play)], capture_output=True, text=True, timeout=120,
                          env={**os.environ, "ANSIBLE_ROLES_PATH": str(ROLES), "ANSIBLE_CONFIG": str(tmp_path / "ansible.cfg")})
    assert done.returncode == 0, done.stdout + done.stderr
    assert git(installed, "rev-parse", "HEAD") == before
    assert stat.S_IMODE(state.stat().st_mode) == 0o775
    assert "changed=0" in done.stdout


# ── secrets ──

def all_tasks(path):
    def walk(items):
        for task in items or []:
            for key in ("block", "always", "rescue"):
                yield from walk(task.get(key))
            yield task
    return list(walk(yaml.safe_load(path.read_text())))


def test_no_password_or_setup_key_in_an_environment_or_on_a_command_line():
    for path in list(ROLES.glob("*/tasks/*.yml")):
        for task in all_tasks(path):
            exposed = json.dumps([task.get(k) for k in ("environment", "ansible.builtin.command", "ansible.builtin.shell", "ansible.builtin.script")])
            assert "vault_admin_first_pass" not in exposed and "vault_netbird_setup_key" not in exposed, f"{path.name}: {task.get('name')}"
            assert "ZENOH_ADMIN_FIRST_PASS:" not in exposed and "EFDI_STEP_TOKEN" not in exposed, f"{path.name}: {task.get('name')}"
            if "vault_admin_first_pass }}" in json.dumps(task.get("ansible.builtin.copy")) or "vault_netbird_setup_key }}" in json.dumps(task.get("ansible.builtin.copy")):
                assert task.get("no_log") is True, task["name"]


def test_netbird_is_skipped_without_a_setup_key():
    tasks = all_tasks(ROLES / "netbird/tasks/main.yml")
    join = next(t for t in tasks if t.get("name", "").startswith("Join the mesh"))
    assert "netbird_joining" in json.dumps(join["when"])
    after = next(t for t in tasks if t.get("name") == "Check the peer")
    assert "netbird_wt0.rc == 0" in after["when"] and "netbird_joining" in after["when"]


def test_a_gateway_on_its_own_needs_no_mesh_vpn_and_nobodys_ca():
    """efdi_overlay: none and efdi_certificate: own in the inventory; the defaults are what the play always did."""
    play = yaml.safe_load((ROLES.parent / "playbooks/gateway.yml").read_text())[0]
    roles = {r["role"]: r.get("when") for r in play["roles"] if isinstance(r, dict)}
    assert roles["netbird"] == "efdi_overlay == 'netbird'"
    given = next(t for t in all_tasks(GATEWAY / "tasks/install.yml") if t["name"].startswith("Install EFDI-Gateway"))["environment"]
    assert given["EFDI_OVERLAY"] == "{{ efdi_overlay }}" and given["EFDI_INSTALL_CERTIFICATE"] == "{{ efdi_certificate }}"
    assert "efdi_certificate_names" in given["EFDI_OWN_CERT_NAMES"]
    defaults = yaml.safe_load((ROLES.parent / "inventory/group_vars/gateways/main.yml").read_text())
    assert (defaults["efdi_overlay"], defaults["efdi_certificate"]) == ("netbird", "later")


def test_group_vars_load_with_an_external_inventory():
    beside = ROOT / "ansible/playbooks/group_vars"
    assert beside.is_symlink() and (beside / "gateways/main.yml").is_file()


# ── code from the workstation ──

def test_the_code_comes_as_bundles_and_points_at_the_site_repository(tmp_path):
    program, source, machine = tmp_path / "program", tmp_path / "source", tmp_path / "machine"
    repository(program, "main.py")
    repository(source, "start")
    git(source, "submodule", "--quiet", "add", str(program), "transformer")
    git(source, "commit", "-qm", "link")
    git(source, "tag", "v1")
    code, module = tmp_path / "code.bundle", tmp_path / "module.bundle"
    git(source, "bundle", "create", str(code), "HEAD", "--tags")
    git(source / "transformer", "bundle", "create", str(module), "HEAD")
    shutil.rmtree(program)                                   # the machine reaches no repository
    machine.mkdir()
    url = "https://git.example.org/x/gateway.git"
    for _ in range(2):
        subprocess.run(["bash", str(GATEWAY / "files/receive-code.sh"), str(machine), url, str(code), str(module)], check=True, capture_output=True)
    assert git(machine, "rev-parse", "HEAD") == git(source, "rev-parse", "HEAD")
    assert (machine / "transformer/main.py").is_file()
    assert git(machine, "remote", "get-url", "origin") == url
    assert git(machine, "rev-parse", "--abbrev-ref", "HEAD") == "main" and git(machine, "tag") == "v1"


def test_the_submodule_keeps_its_real_address_and_the_next_bundle_and_the_next_update_work(tmp_path):
    """Left at the bundle, which is gone after the run, the first scripts/update.sh stopped at the fetch of transformer/."""
    program, source, machine = tmp_path / "program", tmp_path / "source", tmp_path / "machine"
    repository(program, "main.py")
    repository(source, "start")
    git(source, "submodule", "--quiet", "add", str(program), "transformer")
    git(source, "commit", "-qm", "link")
    machine.mkdir()

    def send(number):
        code, module = tmp_path / f"code{number}.bundle", tmp_path / f"module{number}.bundle"
        git(source, "bundle", "create", str(code), "HEAD")
        git(source / "transformer", "bundle", "create", str(module), "HEAD")
        program.rename(tmp_path / "away")                    # the machine reaches no repository while the code comes
        subprocess.run(["bash", str(GATEWAY / "files/receive-code.sh"), str(machine), str(source), str(code), str(module)], check=True, capture_output=True)
        (tmp_path / "away").rename(program)
        code.unlink()
        module.unlink()
        assert git(machine / "transformer", "remote", "get-url", "origin") == str(program)
        assert git(machine, "config", "submodule.transformer.url") == str(program)

    def newer(text):
        (program / "main.py").write_text(text)
        git(program, "commit", "-qam", text)
        git(source / "transformer", "pull", "-q")
        git(source, "commit", "-qam", text)

    send(1)
    newer("2")
    send(2)
    assert (machine / "transformer/main.py").read_text() == "2"
    newer("3")
    git(machine, "pull", "-q")
    release = f"cd {machine} && export GIT_CONFIG_COUNT=1 GIT_CONFIG_KEY_0=protocol.file.allow GIT_CONFIG_VALUE_0=always && . {ROOT}/scripts/_release.sh && release_modules"
    done = subprocess.run(["bash", "-c", release], capture_output=True, text=True)
    assert done.returncode == 0, done.stderr
    assert (machine / "transformer/main.py").read_text() == "3"


# ── what a new gateway is connected to, and its certificate ──

spec = importlib.util.spec_from_file_location("gateway_state", ROLES / "gateway_verify/files/gateway_state.py")


def state_of(repo):
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module.look(repo)


def install(tmp_path, organisation=None, days=30):
    repo, pod = tmp_path / "gateway", tmp_path / "gateway/state"
    identity = pod / "certs/identity"
    identity.mkdir(parents=True)
    (repo / "compose").mkdir()
    (pod / "zenoh").mkdir()
    (repo / "compose/.env").write_text(f"POD_STATE_DIR={pod}\nPARTNER_NAMESPACE=gateway1\nBUNDLE_DIR={pod}/certs\n")
    (pod / "zenoh/config.json5").write_text('{ mode: "router", listen: { endpoints: ["tcp/127.0.0.1:7448"] } }')
    if organisation:
        # Made here and not with openssl: 3.0 cannot make a certificate that has ended.
        key, now = ec.generate_private_key(ec.SECP256R1()), datetime.now(timezone.utc)
        name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "gateway1"), x509.NameAttribute(NameOID.ORGANIZATION_NAME, organisation)])
        made = x509.CertificateBuilder().subject_name(name).issuer_name(name).public_key(key.public_key()).serial_number(1)
        made = made.not_valid_before(now - timedelta(days=60)).not_valid_after(now + timedelta(days=days)).sign(key, hashes.SHA256())
        (identity / "gateway1-cert.pem").write_bytes(made.public_bytes(serialization.Encoding.PEM))
    return repo, pod


def test_a_new_gateway_is_connected_to_nothing_and_its_bootstrap_certificate_is_not_the_real_one(tmp_path):
    repo, _ = install(tmp_path, "EFDI-Bootstrap")
    assert state_of(repo) == {"certificate": "bootstrap", "connected": []}


@pytest.mark.parametrize("organisation, days, expected", [("Example", 30, "ok"), (None, 30, "missing"), ("Example", -1, "expired")])
def test_certificate(tmp_path, organisation, days, expected):
    repo, _ = install(tmp_path, organisation, days)
    assert state_of(repo)["certificate"] == expected


def test_every_connection_is_listed_without_its_address_or_secret(tmp_path):
    repo, pod = install(tmp_path, "Example")
    (pod / "zenoh/config.json5").write_text(json.dumps({"connect": {"endpoints": [
        "tls/fabric.example.org:7447", "tls/swarm.example.org:7447#root_ca_certificate_file=/etc/zenoh/tls/swarm/ca.pem",
        "tls/peer.example.org:7447#efdi_gateway_peer=gateway2"]}}))
    (pod / "zenoh/gateway-sync.json").write_text(json.dumps({"members": [{"name": "gateway1"}, {"name": "gateway2"}]}))
    (pod / "zenoh/tak-servers.json").write_text(json.dumps([{"name": "a"}]))
    (pod / "zenoh/sitaware-nvg-import.json").write_text(json.dumps([{"url": "https://sw/secret-export"}]))
    with (repo / "compose/.env").open("a") as env:
        env.write("TAK_HOST=tak.example.org\nSITAWARE_URL=https://sw.example.org\n")
    found = state_of(repo)["connected"]
    assert {line.split(":")[0] for line in found} == {"fabric", "swarm", "peers", "sync", "tak", "sitaware"}
    assert not any("example" in line or "secret" in line for line in found)


def test_ansible_cfg_has_no_inline_comment():
    """An inline # is part of the value there: ssh took it as a host name."""
    assert not [line for line in (ROOT / "ansible/ansible.cfg").read_text().splitlines() if "=" in line and "#" in line]


def test_the_play_needs_no_collection_unless_the_firewall_is_asked_for():
    """A module of a missing collection in a task file that is always loaded stops the whole play."""
    assert not [k for t in all_tasks(ROLES / "gateway_base/tasks/main.yml") for k in t if k.startswith("community.")]


def test_the_security_upgrade_files_are_the_ones_the_installer_writes():
    """Else the installer and the play rewrite each other's file and every second run reports a change."""
    script = (ROOT / "scripts/_os.sh").read_text()
    written = [task["ansible.builtin.copy"] for task in all_tasks(ROLES / "gateway_base/tasks/main.yml") if "ansible.builtin.copy" in task]
    assert len(written) == 2
    for copy in written:
        assert f"tee {copy['dest']} >/dev/null <<'CONF'\n{copy['content']}CONF\n" in script, copy["dest"]


@pytest.mark.parametrize("installed, file_there, vault, stays", [
    (False, False, "", True),            # first install: made and kept
    (True, True, "", True),              # the first install stopped half way: the console may get this password now
    (True, False, "", False),            # installed by hand: nothing to keep
    (False, False, "from-vault", False)])
def test_which_password_file_stays(installed, file_there, vault, stays):
    jinja2 = pytest.importorskip("jinja2")
    expression = next(t for t in all_tasks(GATEWAY / "tasks/install.yml") if t["name"] == "Where the first admin password is")["ansible.builtin.set_fact"]["efdi_password_stays"]
    environment = jinja2.Environment()
    environment.filters["bool"] = lambda value: str(value).lower() in ("true", "1", "yes")
    said = environment.from_string(expression).render(efdi_installed=installed, vault_admin_first_pass=vault, efdi_password_there={"stat": {"exists": file_there}})
    assert (said.strip() == "True") is stays


def test_check_mode_stops_cleanly_on_a_new_machine():
    """On an empty machine the package lists and the packages are missing in check mode: it must say so, not fail half way."""
    play = yaml.safe_load((ROLES.parent / "playbooks/gateway.yml").read_text())[0]
    stop = next(t for t in play["pre_tasks"] if t.get("ansible.builtin.meta") == "end_host")
    assert stop["when"] == ["ansible_check_mode", "not efdi_in_place.stat.exists"]


def test_the_copy_the_installer_keeps_holds_no_password():
    """After a first install that stopped half way, install.sh copies compose/.env, password and all, to .env.bak-install."""
    scrub = next(t for t in all_tasks(GATEWAY / "tasks/install.yml") if "ansible.builtin.replace" in t)
    replace = scrub["ansible.builtin.replace"]
    assert replace["path"].endswith("/compose/.env.bak-install") and scrub["no_log"] is True and scrub["diff"] is False
    assert re.sub(replace["regexp"], replace["replace"], "A=1\nZENOH_ADMIN_FIRST_PASS=secret\nB=2\n", flags=re.M) == "A=1\nZENOH_ADMIN_FIRST_PASS=\nB=2\n"


@pytest.mark.parametrize("files, left", [({".env": "ZENOH_ADMIN_FIRST_PASS=\n"}, "0"), ({".env": "ZENOH_ADMIN_FIRST_PASS=\n", ".env.bak-install": "ZENOH_ADMIN_FIRST_PASS=x\n"}, "1")])
def test_the_password_check_reads_the_copy_too(tmp_path, files, left):
    (tmp_path / "compose").mkdir()
    for name, text in files.items():
        (tmp_path / "compose" / name).write_text(text)
    check = next(t for t in all_tasks(ROLES / "gateway_verify/tasks/main.yml") if "bootstrap password is gone" in t["name"])
    command = check["ansible.builtin.shell"].replace("{{ efdi_repo_dir }}", str(tmp_path))
    assert subprocess.run(command, shell=True, capture_output=True, text=True).stdout.strip() == left


@pytest.mark.parametrize("role", ["netbird", "gateway_verify"])
def test_what_only_reads_runs_in_check_mode_too(role):
    """Check mode on an installed gateway: a skipped read leaves its register empty and the next task fails with a message nobody understands."""
    reads = [t for t in all_tasks(ROLES / role / "tasks/main.yml")
             if t.get("changed_when") is False and {"ansible.builtin.command", "ansible.builtin.shell", "ansible.builtin.script", "ansible.builtin.uri"} & set(t)
             or "ansible.builtin.uri" in t]
    assert reads and not [t["name"] for t in reads if t.get("check_mode") is not False]


def test_a_reinstall_says_that_the_connections_were_not_judged():
    jinja2 = pytest.importorskip("jinja2")
    said = next(t for t in all_tasks(ROLES / "gateway_verify/tasks/main.yml") if t["name"] == "Connections")["ansible.builtin.debug"]["msg"]
    render = lambda **v: jinja2.Environment().from_string(said).render(**v)
    again = render(efdi_installed=True, efdi_reinstall="true", gateway_state={"connected": ["sync: 2", "tak: 1"]})
    assert "not judged" in again and "sync: 2" in again and "tak: 1" in again
    assert "not judged" not in render(efdi_installed=False, gateway_state={"connected": []})
