"""scripts/install.sh run as a whole in a throwaway checkout with stand-ins for Docker and the other scripts: a first install works without
questions, and running it again on a working gateway keeps that gateway's identity, router config and settings."""
import shutil
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
REAL = ("install.sh", "migrate-layout.sh", "_ask.sh", "_netbird.sh", "_deps.sh", "_release.sh", "scrub_admin_secret.sh")
STAND_INS = ("start.sh", "reinstall.sh", "service-perms.sh", "install-mediamtx.sh", "install-boot-unit.sh", "install-logrotate.sh", "install-crl-fetch.sh",
             "ensure-gst-zenoh.sh")
ANSWERS = {"EFDI_INSTALL_UNATTENDED": "1", "EFDI_INSTALL_YES": "1", "EFDI_INSTALL_ACTION": "reconfigure", "EFDI_INSTALL_MODE": "production",
           "EFDI_INSTALL_CONNECT": "no", "EFDI_OS_AUTO_SECURITY": "0", "ZENOH_ADMIN_FIRST_PASS": "a-long-test-password"}


def _script(path: Path, body: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("#!/bin/bash\n" + body + "\n")
    path.chmod(0o755)


class Host:
    def __init__(self, tmp_path: Path):
        self.repo, self.state, self.bin, self.home = tmp_path / "repo", tmp_path / "state", tmp_path / "bin", tmp_path
        for name in REAL:
            (self.repo / "scripts").mkdir(parents=True, exist_ok=True)
            shutil.copy(ROOT / "scripts" / name, self.repo / "scripts" / name)
        # The machine that runs the tests may wait for a reboot itself.
        self.reboot_mark, installer = tmp_path / "reboot-required", self.repo / "scripts" / "install.sh"
        text = installer.read_text()
        assert "/var/run/reboot-required" in text
        installer.write_text(text.replace("/var/run/reboot-required", str(self.reboot_mark)))
        for name in STAND_INS:
            _script(self.repo / "scripts" / name, "exit 0")
        (self.repo / "compose" / "zenoh-admin").mkdir(parents=True)
        for name in ("requirements.txt", "zenoh-admin/requirements.txt", "docker-compose.yml"):
            (self.repo / "compose" / name).write_text("")
        _script(self.repo / "compose" / "venv" / "bin" / "pip", "exit 0")
        _script(self.bin / "docker", 'case "$*" in *"ps -q"*) echo c1;; *) echo "Docker version 1.0, build x";; esac')
        _script(self.bin / "sudo", 'exec "$@"')
        for name in ("gcc", "shellcheck", "envsubst", "apt-get", "dnf"):
            _script(self.bin / name, "exit 0")
        self.env_file = self.repo / "compose" / ".env"

    def install(self, **extra):
        done = subprocess.run(["bash", str(self.repo / "scripts" / "install.sh")], capture_output=True, text=True, timeout=60, stdin=subprocess.DEVNULL, start_new_session=True,
                              env={"PATH": f"{self.bin}:/usr/bin:/bin", "HOME": str(self.home), "USER": "op", "POD_STATE_DIR": str(self.state), **ANSWERS, **extra})
        return done.returncode, done.stdout + done.stderr

    def settings(self) -> dict:
        return dict(line.split("=", 1) for line in self.env_file.read_text().splitlines() if "=" in line and not line.startswith("#"))


@pytest.fixture
def host(tmp_path):
    return Host(tmp_path)


def test_a_first_production_install_needs_no_overlay_setting(host):
    """The line EFDI_OVERLAY= is not there on a first install; looking for it ended the installer without a word."""
    code, text = host.install()
    assert code == 0, text[-1500:]
    settings = host.settings()
    assert settings["EFDI_OVERLAY"] == "netbird" and settings["PARTNER_NAMESPACE"] and settings["POD_STATE_DIR"] == str(host.state)
    assert (host.state / "zenoh" / "config.json5").is_file() and (host.env_file.stat().st_mode & 0o777) == 0o600


def test_a_gateway_on_its_own_gets_its_certificate_from_its_own_ca(host):
    """No CA of anybody else, no mesh VPN: the installer asks scripts/pki/own-certificate.sh, with the name of the gateway and its address."""
    _script(host.repo / "scripts" / "pki" / "own-certificate.sh", f'echo "$EFDI_ADMIN_USER ${{#EFDI_ADMIN_PASS}} $*" > {host.home}/asked')
    code, text = host.install(EFDI_OVERLAY="none", EFDI_INSTALL_CERTIFICATE="own", PARTNER_NAMESPACE="gateway9", EFDI_OWN_CERT_NAMES="192.0.2.7 gw.example.org")
    assert code == 0, text[-1500:]
    assert (host.home / "asked").read_text() == "admin 20 gateway9 192.0.2.7 gw.example.org\n"
    assert host.settings()["EFDI_OVERLAY"] == "none" and "a-long-test-password" not in text
    assert "throwaway self-signed identity — the pod is NOT" not in text


def test_no_certificate_is_made_unless_asked_for(host):
    _script(host.repo / "scripts" / "pki" / "own-certificate.sh", f"touch {host.home}/asked")
    code, text = host.install()
    assert code == 0 and not (host.home / "asked").exists() and "NOT yet secured" in text
    assert host.install(EFDI_INSTALL_CERTIFICATE="mine")[0] == 2


def test_the_piped_form_needs_no_terminal_when_it_is_unattended(host):
    """curl … | bash from a program: the first part only clones and starts the installer of the clone."""
    origin = host.home / "origin"
    shutil.copytree(host.repo, origin)
    (origin / "transformer").mkdir()
    (origin / "transformer" / "main.py").write_text("")
    for command in (["init", "-q", "-b", "main"], ["add", "-A"], ["-c", "user.name=t", "-c", "user.email=t@example.org", "commit", "-qm", "one"]):
        subprocess.run(["git", "-C", str(origin), *command], check=True)
    target, elsewhere = host.home / "gateway", host.home / "empty"
    elsewhere.mkdir()
    target.mkdir()
    done = subprocess.run(["bash"], input=(origin / "scripts" / "install.sh").read_text(), capture_output=True, text=True, timeout=60, cwd=elsewhere, start_new_session=True,
                          env={"PATH": f"{host.bin}:/usr/bin:/bin", "HOME": str(host.home), "USER": "op", "POD_STATE_DIR": str(host.state), **ANSWERS,
                               "EFDI_REPO_URL": str(origin), "INSTALL_DIR": str(target)})
    assert done.returncode == 0, (done.stdout + done.stderr)[-1500:]
    assert (target / "compose" / ".env").is_file()


def test_a_machine_that_waits_for_a_reboot_is_not_installed(host):
    """Exit code 3: the Ansible play reboots and runs the installer again."""
    host.reboot_mark.touch()
    assert host.install()[0] == 3 and not host.env_file.exists()


def test_a_first_install_takes_the_name_it_is_given(host):
    """Ansible passes the namespace and prefix."""
    code, text = host.install(PARTNER_NAMESPACE="gateway9", NAMESPACE_PREFIX="xx/org")
    assert code == 0, text[-1500:]
    assert host.settings()["PARTNER_NAMESPACE"] == "gateway9" and host.settings()["NAMESPACE_PREFIX"] == "xx/org"
    assert (host.state / "namespace-prefix").read_text().strip() == "xx/org"
    assert (host.state / "certs" / "identity" / "gateway9-cert.pem").is_file()
    key = host.state / "certs" / "ca" / "efdi-ca-root-key.pem"
    assert (key.stat().st_mode & 0o777) == 0o600 and not (host.state / "certs" / "identity" / key.name).exists()


def test_reconfigure_on_a_working_gateway_keeps_what_it_is(host):
    code, text = host.install(PARTNER_NAMESPACE="gateway9", NAMESPACE_PREFIX="xx/org")
    assert code == 0, text[-1500:]
    bundle = host.home / "elsewhere"
    shutil.move(host.state / "certs", bundle)
    identity = bundle / "identity"
    for name in ("efdi-ca-root.pem", "gateway9-cert.pem", "gateway9-key.pem"):
        (identity / name).write_text("the real " + name)
    (bundle / "ca" / "efdi-ca-root-key.pem").unlink()               # a real CA's key is never on the gateway
    (host.state / "zenoh" / "config.json5").write_text("{ the: 'real config' }")
    (host.state / "data-topic-prefix").write_text("xx/data\n")
    live = {"BUNDLE_DIR": str(bundle), "EFDI_CERT_DIR": str(identity), "TAK_HOST": "tak.example.org", "TAK_PORT": "8089", "SITAWARE_URL": "https://sw.example.org",
            "SITAWARE_USER": "u", "CAT48_TCP": "1", "CAT21_PORT": "50021", "ZENOH_LOG": "debug", "ZENOH_ADMIN_DB_PORT": "5544", "EFDI_OVERLAY": "none", "MY_OWN": "a=b c",
            "ZENOH_LOCAL_ENDPOINT": "tcp/127.0.0.1:7555"}
    before = {**host.settings(), **live}
    host.env_file.write_text("".join(f"{k}={v}\n" for k, v in before.items()))

    code, text = host.install(PARTNER_NAMESPACE="another", NAMESPACE_PREFIX="other")
    assert code == 0, text[-1500:]
    after = host.settings()
    assert {k: (v, after.get(k)) for k, v in before.items() if after.get(k) != v and k != "ZENOH_ADMIN_FIRST_PASS"} == {}
    for name in ("efdi-ca-root.pem", "gateway9-cert.pem", "gateway9-key.pem"):
        assert (identity / name).read_text() == "the real " + name
    assert (host.state / "zenoh" / "config.json5").read_text() == "{ the: 'real config' }"
    assert (host.state / "data-topic-prefix").read_text() == "xx/data\n"


def test_a_setting_given_at_the_call_is_written_once(host):
    host.install()
    code, text = host.install(TAK_HOST="tak2.example.org")
    assert code == 0 and host.env_file.read_text().count("TAK_HOST=") == 1 and host.settings()["TAK_HOST"] == "tak2.example.org", text[-800:]


def test_half_an_identity_is_set_aside_not_overwritten(host):
    identity = host.state / "certs" / "identity"
    identity.mkdir(parents=True)
    (identity / "efdi-ca-root.pem").write_text("a CA of its own")
    code, text = host.install()
    assert code == 0, text[-1500:]
    assert [p.read_text() for p in (host.state / "certs").glob("identity.before-*/efdi-ca-root.pem")] == ["a CA of its own"]


def test_an_unattended_install_never_asks_twice(host):
    code, text = host.install(ZENOH_ADMIN_FIRST_PASS="short")
    assert code == 2 and text.count("Minimum 12") == 1


def test_an_unattended_install_that_has_to_wait_for_a_reboot_is_not_a_success(host):
    """`dnf` and `needs-restarting` stand in for a host with a new kernel; Ansible read exit code 0 as installed."""
    (host.bin / "apt-get").unlink()
    _script(host.bin / "needs-restarting", "exit 1")
    if shutil.which("apt-get", path="/usr/bin:/bin"):
        pytest.skip("this host has apt: the dnf branch is not taken")
    code, _ = host.install()
    assert code == 3 and not host.env_file.exists()


def test_reconfigure_on_a_gateway_with_the_old_folder_name_keeps_its_certificates(host):
    """The console mounts identity/: a host that still has local/ moves before the installer makes anything."""
    code, text = host.install(PARTNER_NAMESPACE="gateway9", NAMESPACE_PREFIX="xx/org")
    assert code == 0, text[-1500:]
    certs = host.state / "certs"
    (certs / "identity").rename(certs / "local")
    for name in ("efdi-ca-root.pem", "gateway9-cert.pem", "gateway9-key.pem"):
        (certs / "local" / name).write_text("the real " + name)
    host.env_file.write_text("".join(f"{k}={v}\n" for k, v in {**host.settings(), "EFDI_CERT_DIR": str(certs / "local")}.items()))
    code, text = host.install()
    assert code == 0, text[-1500:]
    assert (certs / "identity" / "gateway9-cert.pem").read_text() == "the real gateway9-cert.pem" and (certs / "local").is_symlink()
    assert host.settings()["EFDI_CERT_DIR"] == str(certs / "identity")
