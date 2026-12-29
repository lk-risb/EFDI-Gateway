"""scripts/update.sh run as a whole in a throwaway checkout, with stand-ins for Docker, Python and the other scripts: whichever step fails after
the shutdown, the containers and services that were running before the update run after it."""
import os
import re
import shutil
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
REAL = ("update.sh", "_spinner.sh", "_release.sh", "_deps.sh", "cleanup_stale_pycache.sh", "check_docker_disk_space.sh", "scrub_admin_secret.sh")
STAND_INS = ("start.sh", "stop.sh", "health.sh", "ensure-gst-zenoh.sh", "migrate-layout.sh", "service-perms.sh", "install-mediamtx.sh",
             "install-boot-unit.sh", "install-logrotate.sh", "install-crl-fetch.sh")


def _script(path: Path, body: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("#!/bin/bash\n" + body + "\n")
    path.chmod(0o755)


@pytest.fixture
def checkout(tmp_path):
    repo, log, state = tmp_path / "repo", tmp_path / "calls", tmp_path / "state"
    for name in REAL:
        (repo / "scripts").mkdir(parents=True, exist_ok=True)
        shutil.copy(ROOT / "scripts" / name, repo / "scripts" / name)
    # each stand-in notes its call; the first call that matches $FAIL fails, and is noted as failed
    note = f"""line="$(basename "$0") $*"
if [ -n "${{FAIL:-}}" ] && [[ "$line" == *"$FAIL"* ]] && ! grep -q '^FAILED' {log} 2>/dev/null; then echo "FAILED $line" >> {log}; exit 1; fi
echo "$line" >> {log}"""
    for name in STAND_INS:
        _script(repo / "scripts" / name, note)
    _script(repo / "scripts" / "_os.sh", "os_ensure_packages() { :; }; os_auto_security() { :; }; os_patch() { :; }")
    _script(repo / "scripts" / "_selftest.sh", "efdi_selftest() { :; }")
    (state / "zenoh").mkdir(parents=True)
    (state / "zenoh" / "config.json5").write_text("{}")
    (repo / "compose" / "zenoh-admin").mkdir(parents=True)
    (repo / "compose" / "requirements.txt").write_text("")
    (repo / "compose" / "zenoh-admin" / "requirements.txt").write_text("")
    (repo / "compose" / "docker-compose.yml").write_text("services: {}\n")
    (repo / "compose" / ".env").write_text(f"POD_STATE_DIR={state}\nBUNDLE_DIR={state}\nEFDI_DB_DATA_DIR={state}/db\nZENOH_ADMIN_FIRST_PASS=\n")
    _script(repo / "compose" / "venv" / "bin" / "python3", "exit 0")
    _script(tmp_path / "bin" / "docker", note + """
compose="$(dirname "$0")/../repo/compose/docker-compose.yml"
case "$*" in *"up -d"*) if grep -q 'admin dies' "$compose"; then touch "$HOME/admin-died"; else rm -f "$HOME/admin-died"; fi;; esac
case "$*" in *"config --services"*) printf 'zenoh-router\\nzenoh-admin\\n';;
*"--services --status running"*) echo zenoh-router; [ -e "$HOME/admin-died" ] || echo zenoh-admin; [[ "$*" == *--orphans=false* ]] || echo "${REMOVED:-}";;
*"up -d"*removed-service*) echo "no such service: removed-service" >&2; exit 1;; *Health.Status*) echo healthy;; info*) echo /;; esac""")
    _script(tmp_path / "bin" / "sudo", 'exec "$@"')
    _script(tmp_path / "bin" / "getent", "exit 0")
    git = ["git", "-c", "user.name=t", "-c", "user.email=t@example.org", "-c", "commit.gpgsign=false", "-c", "core.hooksPath=/dev/null", "-C", str(repo)]
    (repo / ".gitignore").write_text("compose/.env\ncompose/venv/\n")
    subprocess.run(["git", "init", "-q", "--bare", "-b", "main", str(tmp_path / "origin.git")], check=True)
    for args in (["init", "-q", "-b", "main"], ["add", "-A"], ["commit", "-qm", "one"], ["remote", "add", "origin", str(tmp_path / "origin.git")], ["push", "-q", "-u", "origin", "main"]):
        subprocess.run(git + args, check=True, capture_output=True)

    def update(fail="", removed="", words=()):
        done = subprocess.run(["bash", str(repo / "scripts" / "update.sh"), "--yes", *words], capture_output=True, text=True, timeout=60, stdin=subprocess.DEVNULL, start_new_session=True,
                              env={"PATH": f"{tmp_path / 'bin'}:/usr/bin:/bin", "HOME": str(tmp_path), "EFDI_OS_AUTO_SECURITY": "0", "FAIL": fail, "REMOVED": removed,
                                   "EFDI_UPDATE_MIN_FREE_MB": "0", "EFDI_LOOK_S": "0.1"})
        return done.returncode, log.read_text().splitlines() if log.exists() else [], done.stdout + done.stderr
    return update


def _runs(calls: list[str]) -> bool:
    """After the shutdown, and after the step that failed, the containers and the services were started."""
    stopped = max(i for i, line in enumerate(calls) if line.startswith("docker compose") and line.endswith(" stop"))
    failed = next((i for i, line in enumerate(calls) if line.startswith("FAILED")), stopped)
    after = calls[max(stopped, failed) + 1:]
    return any(" up -d " in line and "zenoh-router" in line for line in after) and "start.sh --restore" in after


def test_the_console_can_write_the_two_prefix_files_after_an_update_without_root(checkout, tmp_path):
    """The nightly update has no root: service-perms.sh was refused, one file stayed read-only and the console could save no router settings (2026-12-29)."""
    file = tmp_path / "state" / "data-topic-prefix"
    file.write_text("xx/unit\n")
    file.chmod(0o644)
    _script(tmp_path / "bin" / "sudo", "exit 1")
    _script(tmp_path / "bin" / "chgrp", f'echo "chgrp $*" >> {tmp_path}/groups')
    checkout()
    assert file.stat().st_mode & 0o060 == 0o060 and file.read_text() == "xx/unit\n"
    said = (tmp_path / "groups").read_text()
    assert f"chgrp 10001 {file}\n" in said and f"chgrp 10001 {tmp_path}/state/namespace-prefix\n" in said, said


def test_an_update_ends_with_everything_running(checkout):
    code, calls, text = checkout()
    assert code == 0 and _runs(calls), text[-1500:]


def test_a_container_the_new_version_no_longer_has_does_not_end_the_update(checkout):
    code, calls, text = checkout(removed="removed-service")
    assert code == 0 and _runs(calls), "\n".join(calls) + text[-1500:]


def test_the_images_are_built_while_the_old_services_still_run(checkout):
    """Building the router takes minutes: the data stops only for the restart."""
    code, calls, text = checkout()
    built = next(i for i, line in enumerate(calls) if line.endswith(" build"))
    stopped = next(i for i, line in enumerate(calls) if line.startswith("stop.sh") or line.endswith(" stop"))
    assert code == 0 and built < stopped, "\n".join(calls) + text[-1500:]


@pytest.mark.parametrize("step", ["up -d --remove-orphans", "start.sh --restore", "restart zenoh-admin-proxy"])
def test_a_step_that_fails_after_the_shutdown_starts_everything_again(checkout, step):
    code, calls, text = checkout(step)
    assert any(line.startswith("FAILED") for line in calls), "the step under test was never reached\n" + text[-1500:]
    assert code != 0 and _runs(calls), "\n".join(calls) + text[-1500:]


def _offer(tmp_path, script: str, text: str) -> tuple:
    """The origin gets a newer version with this at the end of one script. -> (git in the checkout, the commit it is on now)"""
    repo = tmp_path / "repo"

    def git(*args):
        return subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=t@example.org", "-c", "commit.gpgsign=false", "-c", "core.hooksPath=/dev/null",
                               "-C", str(repo), *args], check=True, capture_output=True, text=True).stdout.strip()
    before = git("rev-parse", "HEAD")
    with open(repo / "scripts" / script, "a", encoding="utf-8") as file:
        file.write(text)
    git("commit", "-qam", "newer")
    git("push", "-q", "origin", "main")
    git("reset", "-q", "--hard", before)
    return git, before


@pytest.mark.parametrize("finished_before", [False, True])
def test_a_release_that_does_not_start_is_taken_back(checkout, tmp_path, finished_before):
    """With every service that ran before, also the ones that the failed version did not start any more."""
    pids, asked = tmp_path / "state" / ".pids", tmp_path / "asked"
    git, before = _offer(tmp_path, "start.sh", f'echo "$EFDI_RESTORE_RUNNING" >> {asked}\n')
    git("reset", "-q", "--hard", "origin/main")
    if finished_before:
        assert checkout()[0] == 0
        (tmp_path / "calls").unlink()
    pids.mkdir()
    for name in ("feed-a", "feed-b"):
        (pids / f"{name}.pid").write_text(str(os.getpid()))
    git, before = _offer(tmp_path, "start.sh", f"rm -f {pids}/feed-b.pid; exit 1\n")
    code, calls, text = checkout()
    assert code != 0 and "The version before runs again" in text, text[-2500:]
    assert git("rev-parse", "HEAD") == before and git("status", "--porcelain") == "" and _runs(calls), text[-2500:]
    assert asked.read_text().split()[-1] == "feed-a,feed-b"


@pytest.mark.parametrize("what", ["program", "container"])
def test_a_release_whose_programs_die_is_taken_back(checkout, tmp_path, what):
    """start.sh and docker say yes to a program that dies right after its start."""
    pid = tmp_path / "state" / ".pids" / "feed-a.pid"
    pid.parent.mkdir()
    pid.write_text(str(os.getpid()))
    git, before = _offer(tmp_path, "start.sh", f"echo {os.getpid()} > {pid}\n")
    git("reset", "-q", "--hard", "origin/main")
    if what == "program":
        git, before = _offer(tmp_path, "start.sh", f"echo 4194999 > {pid}\n")
    else:
        git, before = _offer(tmp_path, "../compose/docker-compose.yml", "# admin dies\n")
    code, calls, text = checkout()
    assert code != 0 and ("feed-a" if what == "program" else "zenoh-admin") in text and "The version before runs again" in text, text[-2500:]
    assert git("rev-parse", "HEAD") == before and _runs(calls)


def test_a_release_that_runs_stays_when_the_self_test_finds_something(checkout, tmp_path):
    """A service that a person has to configure is no fault of the release."""
    git, before = _offer(tmp_path, "_selftest.sh", "efdi_selftest() { return 1; }\n")
    code, calls, text = checkout("health.sh")
    assert code != 0 and git("rev-parse", "HEAD") != before and _runs([c for c in calls if not c.startswith("FAILED")]), text[-2500:]


def test_the_way_back_goes_to_the_version_that_ran_before_and_not_to_an_older_one(checkout, tmp_path):
    """A version that runs but whose check at the end finds something, such as a full disk, never counts as finished."""
    assert checkout()[0] == 0
    git, _ = _offer(tmp_path, "_selftest.sh", "efdi_selftest() { return 1; }\n")
    assert checkout("health.sh")[0] != 0
    ran = git("rev-parse", "HEAD")
    assert ran == git("rev-parse", "origin/main")
    git, before = _offer(tmp_path, "start.sh", "exit 1\n")
    code, _, text = checkout()
    assert code != 0 and git("rev-parse", "HEAD") == before == ran, text[-2500:]


def test_a_version_that_finished_here_once_is_started_again_and_not_left(checkout, tmp_path):
    """An update of the same version that meets a passing fault, such as a busy Docker, must not end on an older version."""
    assert checkout()[0] == 0
    git, _ = _offer(tmp_path, "health.sh", "true\n")
    assert checkout()[0] == 0
    now = git("rev-parse", "HEAD")
    (tmp_path / "calls").unlink()
    code, calls, text = checkout("start.sh --restore", words=("--force",))
    assert code != 0 and git("rev-parse", "HEAD") == now, text[-2500:]


def test_a_fault_after_a_way_back_never_leads_to_the_version_that_failed(checkout, tmp_path):
    """B does not run, so A is back, but its check at the end finds something. A forced update of A then meets a passing fault: not B again."""
    git, before = _offer(tmp_path, "start.sh", "exit 1\n")
    assert checkout()[0] != 0
    assert git("rev-parse", "HEAD") == before
    bad = git("rev-parse", "origin/main")
    git("push", "-q", "-f", "origin", f"{before}:main")
    code, _, text = checkout("start.sh --restore", words=("--force",))
    assert code != 0 and git("rev-parse", "HEAD") == before != bad, text[-2500:]


def test_the_way_back_needs_no_server(checkout, tmp_path):
    git, before = _offer(tmp_path, "health.sh", "true\n")
    assert checkout()[0] == 0 and git("rev-parse", "HEAD") != before
    (tmp_path / "origin.git").rename(tmp_path / "gone")
    code, _, text = checkout(words=("--rollback",))
    assert code == 0 and git("rev-parse", "HEAD") == before, text[-2500:]


@pytest.mark.parametrize("step", ["migrate-layout.sh", " build"])
def test_a_step_that_fails_before_the_shutdown_touches_nothing(checkout, step):
    code, calls, text = checkout(step)
    assert any(line.startswith("FAILED") for line in calls), "the step under test was never reached\n" + text[-1500:]
    assert code != 0 and not any(line.startswith(("start.sh", "stop.sh")) or line.endswith(" stop") for line in calls), text[-1500:]


def test_the_steps_are_counted_right(checkout):
    """"[13/12] Self-test": a step was added, the total beside it was not."""
    code, _, text = checkout()
    shown = re.findall(r"\[(\d+)/(\d+)\] [^\n]+\.\.\.", text)
    assert code == 0 and [int(n) for n, _ in shown] == list(range(1, len(shown) + 1)) and {int(total) for _, total in shown} == {len(shown)}, shown


# ── the public line: the same files under a history that begins with one commit ──

HOME_URL = "https://github.com/lk-risb/EFDI-Gateway.git"


class _Public:
    """That repository. The checkout reads it in place of its own origin, as it reads a bundle that common/update of EFDI-Site brings."""

    def __init__(self, tmp_path):
        self.repo, self.bare = tmp_path / "repo", tmp_path / "public.git"
        self.key, self.origin = tmp_path / "key", str(tmp_path / "origin.git")
        for name in ("key", "stranger"):
            subprocess.run(["ssh-keygen", "-q", "-t", "ed25519", "-N", "", "-f", str(tmp_path / name)], check=True)
        (tmp_path / "state" / "zenoh" / "allowed_signers").write_text('* namespaces="git" ' + (tmp_path / "key.pub").read_text())
        subprocess.run(["git", "init", "-q", "--bare", "-b", "main", str(self.bare)], check=True)
        self.old = self.git("rev-parse", "HEAD")
        self.read_from(self.origin)

    def git(self, *args):
        return subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=t@example.org", "-c", "gpg.format=ssh", "-c", "core.hooksPath=/dev/null", "-C", str(self.repo), *args],
                              check=True, capture_output=True, text=True).stdout.strip()

    def read_from(self, url):
        self.git("config", f"url.{self.bare}.insteadOf", url)

    def release(self, tag, parent=None, script="", text="", key="key"):
        """One more version there, or the first one: with the files of the checkout, and this at the end of one script."""
        if script:
            path = self.repo / "scripts" / script
            before = path.read_text()
            path.write_text(before + text)
            self.git("add", "-A")
        commit = self.git("commit-tree", self.git("write-tree"), "-m", tag, *(["-p", parent] if parent else []))
        if script:
            path.write_text(before)
            self.git("add", "-A")
        self.git("-c", f"user.signingkey={self.key.with_name(key)}", "tag", "-s", tag, "-m", tag, commit)
        self.git("push", "-q", str(self.bare), f"+{commit}:refs/heads/main", tag)
        self.git("tag", "-d", tag)
        return commit

    def now(self):
        return self.git("rev-parse", "HEAD"), self.git("status", "--porcelain"), self.git("config", "remote.origin.url")


def _deployed(tmp_path):
    file = tmp_path / "state" / "deployed-commit"
    return file.read_text().strip() if file.exists() else ""


def test_the_same_files_under_another_history_are_a_normal_update_and_so_are_the_next_ones(checkout, tmp_path):
    public = _Public(tmp_path)
    first = public.release("v0.4.0")
    code, calls, text = checkout(words=("--to", "v0.4.0"))
    assert code == 0 and _runs(calls), text[-2500:]
    assert public.now() == (first, "", HOME_URL) and _deployed(tmp_path) == first
    assert public.git("rev-parse", "--abbrev-ref", "HEAD") == "main"
    public.read_from(HOME_URL)
    second = public.release("v0.4.1", first, "health.sh", "# newer\n")
    code, _, text = checkout(words=("--to", "v0.4.1"))
    assert code == 0 and public.now() == (second, "", HOME_URL) and _deployed(tmp_path) == second, text[-2500:]


def test_a_bad_version_after_the_change_of_history_is_taken_back_to_the_first_public_one(checkout, tmp_path):
    public = _Public(tmp_path)
    first = public.release("v0.4.0")
    assert checkout(words=("--to", "v0.4.0"))[0] == 0
    public.read_from(HOME_URL)
    public.release("v0.4.1", first, "start.sh", "exit 1\n")
    code, calls, text = checkout(words=("--to", "v0.4.1"))
    assert code != 0 and "The version before runs again" in text and _runs(calls), text[-2500:]
    assert public.now() == (first, "", HOME_URL) and _deployed(tmp_path) == first


@pytest.mark.parametrize("wrong", ["other files", "another program", "another key", "no tag"])
def test_another_history_without_the_same_files_and_a_good_signature_is_refused(checkout, tmp_path, wrong):
    public = _Public(tmp_path)
    if wrong == "other files":
        public.release("v0.4.0", None, "health.sh", "# not the same\n")
    elif wrong == "another program":      # only the link of transformer/ differs, and this checkout does not look at links
        public.git("config", "diff.ignoreSubmodules", "all")
        public.git("update-index", "--add", "--cacheinfo", f"160000,{'a' * 40},transformer")
        public.release("v0.4.0")
        public.git("reset", "-q")
    else:
        public.release("v0.4.0", key="stranger" if wrong == "another key" else "key")
    code, calls, text = checkout(words=() if wrong == "no tag" else ("--to", "v0.4.0"))
    assert code != 0 and ("not signed" if wrong == "another key" else "not on the same line of history") in text, text[-1500:]
    assert public.now() == (public.old, "", public.origin) and not [c for c in calls if c.startswith(("stop.sh", "docker compose"))]


@pytest.mark.parametrize("when", ["before the move", "after the move", "after the shutdown"])
def test_a_power_cut_in_the_change_of_history_is_finished_by_the_next_update(checkout, tmp_path, when):
    """The machine is gone at that moment: no trap, no way back. The next run of the job asks for the same version."""
    public = _Public(tmp_path)
    first = public.release("v0.4.0")
    cut, tool = tmp_path / "cut", tmp_path / "bin" / ("docker" if when == "after the shutdown" else "git")
    line = '*" stop"' if tool.name == "docker" else '*"reset -q --soft"*'
    real = tool.read_text() if tool.exists() else ""
    end = f'touch {cut}; kill -9 0'
    _script(tool, f'case "$*" in {line}) [ -e {cut} ] || {{ {"" if when == "before the move" else ":" if real else "/usr/bin/git " + chr(34) + "$@" + chr(34)}\n{end}; }};; esac\n'
            + (real or 'exec /usr/bin/git "$@"'))
    code, _, text = checkout(words=("--to", "v0.4.0"))
    assert code == -9 and cut.exists() and _deployed(tmp_path) != first, text[-1500:]
    assert public.now()[:2] == (public.old if when == "before the move" else first, "")
    public.read_from(public.now()[2])      # the job asks the machine for its address each time
    code, calls, text = checkout(words=("--to", "v0.4.0"))
    assert code == 0 and _runs(calls) and public.now() == (first, "", HOME_URL) and _deployed(tmp_path) == first, text[-2500:]


def test_a_stop_in_the_change_of_history_starts_everything_and_the_next_update_moves_again(checkout, tmp_path):
    assert checkout()[0] == 0
    public = _Public(tmp_path)
    first = public.release("v0.4.0")
    code, calls, text = checkout("start.sh --restore", words=("--to", "v0.4.0"))
    assert code != 0 and "The version before runs again" in text and _runs(calls) and public.now()[:2] == (public.old, ""), text[-2500:]
    public.read_from(HOME_URL)
    code, _, text = checkout(words=("--to", "v0.4.0"))
    assert code == 0 and public.now() == (first, "", HOME_URL) and _deployed(tmp_path) == first, text[-2500:]


def test_the_address_after_the_change_of_history_is_the_one_of_the_installer():
    assert f'EFDI_REPO_URL:-{HOME_URL}}}"' in (ROOT / "scripts" / "install.sh").read_text() and HOME_URL in (ROOT / "scripts" / "_release.sh").read_text()


def test_after_a_power_cut_the_start_at_boot_brings_the_containers_back(checkout, tmp_path):
    """Docker starts no container at boot that something stopped before, so a cut between the stop and the start of an update left the console down, and
    the job on the management machine refuses a gateway with a fault. The real function of start.sh, with the stand-in for Docker."""
    stopped, docker, calls = tmp_path / "state" / "update-stopped", tmp_path / "bin" / "docker", tmp_path / "calls"
    real = docker.read_text()
    _script(docker, f'case "$*" in *" stop") kill -9 0;; esac\n{real}')
    assert checkout()[0] == -9 and stopped.read_text().split() == ["zenoh-admin", "zenoh-router"]
    docker.write_text(real)
    calls.unlink()
    text = (ROOT / "scripts" / "start.sh").read_text()
    function = re.search(r"^start_stopped_containers\(\) \{.*?^\}$", text, re.S | re.M)[0]

    def boot(fail=""):
        return subprocess.run(["bash", "-euc", f"{function}\nstart_stopped_containers"], check=True, capture_output=True, text=True,
                              env={"PATH": f"{tmp_path / 'bin'}:/usr/bin:/bin", "HOME": str(tmp_path), "FAIL": fail,
                                   "POD_STATE_DIR": str(tmp_path / "state"), "COMPOSE_DIR": str(tmp_path / "repo" / "compose"), "ENV_FILE": str(tmp_path / "repo" / "compose" / ".env")})
    boot(fail="up -d")
    assert stopped.exists()      # Docker was not ready: the next start tries again
    boot()
    assert calls.read_text().splitlines()[-1].endswith("up -d zenoh-admin zenoh-router") and not stopped.exists()
    boot()
    assert len(calls.read_text().splitlines()) == 2      # nothing was stopped: nothing is asked of Docker
    stopped.write_text("\n")      # no container ran before the update: `up -d` without a name would start all of them
    boot()
    assert len(calls.read_text().splitlines()) == 2
    assert text.index("\nstart_stopped_containers\n") > text.index('"--service" ]]; then')


@pytest.mark.parametrize("fail", ["", "start.sh --restore", "docker compose build"])
def test_an_update_that_ends_leaves_no_note_of_stopped_containers(checkout, tmp_path, fail):
    checkout(fail)
    assert not (tmp_path / "state" / "update-stopped").exists()
