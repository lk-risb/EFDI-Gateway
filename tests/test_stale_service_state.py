"""update.sh deletes the pid file of a service whose script was removed upstream; the process must not be left running orphaned."""
import os
import pathlib
import subprocess
import sys
import time

ROOT = pathlib.Path(__file__).resolve().parent.parent
SCRIPT = ROOT / "scripts" / "cleanup_stale_pycache.sh"


def _git(cwd, *args):
    subprocess.run(["git", *args], cwd=cwd, check=True, capture_output=True,
                   env={**os.environ, "GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@t", "GIT_COMMITTER_NAME": "t", "GIT_COMMITTER_EMAIL": "t@t"})


def test_a_running_process_of_a_deleted_script_is_stopped_before_its_pid_file_goes(tmp_path):
    repo, state = tmp_path / "repo", tmp_path / "state"
    (repo / "compose" / "layers").mkdir(parents=True)
    (state / ".pids").mkdir(parents=True)
    (repo / "compose" / "layers" / "gone_layer.py").write_text("print(1)\n")
    _git(repo, "init", "-q")
    _git(repo, "add", "-A")
    _git(repo, "commit", "-qm", "one")
    (repo / "compose" / "layers" / "gone_layer.py").unlink()
    _git(repo, "add", "-A")
    _git(repo, "commit", "-qm", "two")

    # a process whose command line names the script, like the real layer's
    proc = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(60)", "compose/layers/gone_layer.py"])
    (state / ".pids" / "gone_layer.pid").write_text(str(proc.pid))
    try:
        subprocess.run(["bash", "-c", f'info() {{ :; }}; . "{SCRIPT}"; cleanup_stale_service_state HEAD~1 HEAD "{state}"'],
                       cwd=repo, check=True, capture_output=True)
        for _ in range(50):
            if proc.poll() is not None:
                break
            time.sleep(0.1)
        assert proc.poll() is not None, "the orphan was left running"
        assert not (state / ".pids" / "gone_layer.pid").exists()
    finally:
        if proc.poll() is None:
            proc.kill()


def test_an_unrelated_process_behind_a_reused_pid_is_not_killed(tmp_path):
    repo, state = tmp_path / "repo", tmp_path / "state"
    (repo / "compose" / "layers").mkdir(parents=True)
    (state / ".pids").mkdir(parents=True)
    (repo / "compose" / "layers" / "gone_layer.py").write_text("print(1)\n")
    _git(repo, "init", "-q")
    _git(repo, "add", "-A")
    _git(repo, "commit", "-qm", "one")
    (repo / "compose" / "layers" / "gone_layer.py").unlink()
    _git(repo, "add", "-A")
    _git(repo, "commit", "-qm", "two")

    proc = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(60)", "something_else.py"])
    (state / ".pids" / "gone_layer.pid").write_text(str(proc.pid))
    try:
        subprocess.run(["bash", "-c", f'info() {{ :; }}; . "{SCRIPT}"; cleanup_stale_service_state HEAD~1 HEAD "{state}"'],
                       cwd=repo, check=True, capture_output=True)
        time.sleep(0.5)
        assert proc.poll() is None, "a process that is not the deleted service was killed"
    finally:
        proc.kill()


def test_a_moved_script_keeps_the_pid_file_and_log_of_its_service(tmp_path):
    """The transformer split moved compose/layers/vendors/tak/tak_layer.py to transformer/; the service tak_layer (tak_bridge.py) runs on."""
    repo, state = tmp_path / "repo", tmp_path / "state"
    (repo / "compose" / "layers").mkdir(parents=True)
    (state / ".pids").mkdir(parents=True)
    (state / "logs").mkdir(parents=True)
    (repo / "compose" / "layers" / "moved_layer.py").write_text("print(1)\n")
    _git(repo, "init", "-q")
    _git(repo, "add", "-A")
    _git(repo, "commit", "-qm", "one")
    (repo / "transformer" / "layers").mkdir(parents=True)
    (repo / "compose" / "layers" / "moved_layer.py").rename(repo / "transformer" / "layers" / "moved_layer.py")
    _git(repo, "add", "-A")
    _git(repo, "commit", "-qm", "two")
    (state / ".pids" / "moved_layer.pid").write_text("999999")
    (state / "logs" / "moved_layer.log").write_text("history\n")
    subprocess.run(["bash", "-c", f'info() {{ :; }}; . "{SCRIPT}"; cleanup_stale_service_state HEAD~1 HEAD "{state}"'],
                   cwd=repo, check=True, capture_output=True)
    assert (state / ".pids" / "moved_layer.pid").exists() and (state / "logs" / "moved_layer.log").exists()
