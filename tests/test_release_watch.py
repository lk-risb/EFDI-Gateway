"""The watcher of new releases: where it looks, what counts as a release, and that it only ever tells."""
import json
import pathlib
import subprocess
import sys

import pytest

ROOT = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "compose/control"))
import ntfy_alerts  # noqa: E402
import release_watch  # noqa: E402


def git(cwd, *args):
    subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=t@example.org", "-c", "commit.gpgsign=false", "-c", "tag.gpgsign=false", *args], cwd=cwd, check=True, capture_output=True)


@pytest.fixture
def server(tmp_path, monkeypatch):
    """A git server folder with EFDI-Gateway (v0.9.0, v0.10.0, a test tag) and EFDI-Edge (v0.2.0); the gateway's checkout is a clone, on v0.9.0."""
    monkeypatch.setattr(release_watch, "PROTOCOLS", "file")
    for name, tags in (("EFDI-Gateway", ("v0.9.0", "v0.10.0", "v1.0.0-rc1", "nightly")), ("EFDI-Edge", ("v0.2.0",))):
        repo = tmp_path / "server" / name
        repo.mkdir(parents=True)
        git(repo, "init", "-q", "-b", "main")
        for tag in tags:
            git(repo, "commit", "-q", "--allow-empty", "-m", tag)
            git(repo, "tag", "-a", tag, "-m", tag)
    git(tmp_path, "clone", "-q", f"file://{tmp_path}/server/EFDI-Gateway", "checkout")
    git(tmp_path / "checkout", "checkout", "-q", "v0.9.0")
    (tmp_path / "state").mkdir()
    return tmp_path


def look(server, setting=""):
    release_watch.check(server / "checkout", server / "state", setting)
    return {row["name"]: row for row in release_watch.news(server / "state")["repositories"]}


def test_it_asks_the_server_this_gateway_came_from(server):
    found = look(server)
    assert found["EFDI-Gateway"]["newest"] == "v0.10.0"                                    # not v0.9.0, and no test release
    assert found["EFDI-Edge"]["newest"] == "v0.2.0"                                        # beside it on the same server: no address in the code
    assert "EFDI-Inter" in found and not found["EFDI-Inter"]["newest"]                     # not there: said, no alarm


def test_the_setting_names_other_places(server):
    found = look(server, f"EFDI-Edge=file://{server}/server/EFDI-Gateway")
    assert list(found) == ["EFDI-Edge"] and found["EFDI-Edge"]["newest"] == "v0.10.0"
    assert look(server, "off") == {}


def test_no_program_can_be_started_through_an_address_and_no_password_is_shown(server, monkeypatch):
    monkeypatch.setattr(release_watch, "PROTOCOLS", "https:ssh")
    found = look(server, f"a=ext::touch {server}/ran, b=--upload-pack=touch {server}/ran, c=https://user:secret-word@127.0.0.1:1/x.git, d=file://{server}/server/EFDI-Edge")
    assert not (server / "ran").exists()
    assert all(row["error"] and not row["newest"] for row in found.values())
    assert "secret-word" not in json.dumps(found)


def test_a_server_that_does_not_answer_keeps_what_was_known(server):
    look(server)
    (server / "server").rename(server / "gone")
    row = look(server)["EFDI-Edge"]
    assert row["newest"] == "v0.2.0" and row["error"]


def test_each_release_is_told_once_and_the_one_we_run_never(server):
    look(server)
    sent = []
    alerts = ntfy_alerts.Alerts(lambda title, *_: sent.append(title))
    ntfy_alerts.tell_releases(alerts, str(server / "state"))
    ntfy_alerts.tell_releases(alerts, str(server / "state"))
    assert sorted(sent) == ["New release: EFDI-Edge v0.2.0", "New release: EFDI-Gateway v0.10.0"]
    again = ntfy_alerts.Alerts(lambda title, *_: sent.append(title))                       # after a restart of the service
    ntfy_alerts.tell_releases(again, str(server / "state"))
    assert len(sent) == 2


def test_the_message_names_the_place_where_the_release_is_installed(server, monkeypatch):
    rows = [{"name": "EFDI-Gateway", "newest": "v2.0.0", "installed": "v1.0.0"}, {"name": "EFDI-Edge", "newest": "v2.0.0", "installed": ""},
            {"name": "EFDI-Inter", "newest": "v2.0.0", "installed": ""}]
    monkeypatch.setattr(release_watch, "news", lambda _dir: {"repositories": rows})
    sent = {}
    ntfy_alerts.tell_releases(ntfy_alerts.Alerts(lambda title, body, *_: sent.update({title.split()[2]: body})), str(server))
    assert "Gateways page" in sent["EFDI-Gateway"]
    assert "Edge routers page, Rollout" in sent["EFDI-Edge"]
    assert "page" not in sent["EFDI-Inter"] and "its own machine" in sent["EFDI-Inter"]


def test_the_release_that_runs_here_is_no_news(server):
    git(server / "checkout", "checkout", "-q", "v0.10.0")
    git(server / "checkout", "commit", "-q", "--allow-empty", "-m", "a change of our own on top")
    look(server)
    sent = []
    ntfy_alerts.tell_releases(ntfy_alerts.Alerts(lambda title, *_: sent.append(title)), str(server / "state"))
    assert sent == ["New release: EFDI-Edge v0.2.0"]


def test_a_message_that_was_not_delivered_is_sent_again(server):
    look(server)

    def broken(*_):
        raise OSError("no network")
    ntfy_alerts.tell_releases(ntfy_alerts.Alerts(broken), str(server / "state"))
    sent = []
    ntfy_alerts.tell_releases(ntfy_alerts.Alerts(lambda title, *_: sent.append(title)), str(server / "state"))
    assert len(sent) == 2


def test_a_changed_setting_is_followed_without_a_restart(server, monkeypatch):
    import threading
    import time
    import release_follow
    monkeypatch.setattr(release_follow, "CHECK_S", 0.05)
    settings, stop = {}, threading.Event()
    release_follow.schedule(server / "checkout", server / "state", stop, settings=lambda: settings)
    try:
        for value, wanted in (("", 3), ("off", 0)):
            settings["RELEASE_SOURCES"] = value
            until = time.time() + 10
            while time.time() < until and (len(release_watch.news(server / "state")["repositories"]) != wanted or not (server / "state/release-news.json").exists()):
                time.sleep(0.05)
            assert len(release_watch.news(server / "state")["repositories"]) == wanted
    finally:
        stop.set()
