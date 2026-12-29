"""The lease from the start of the program: it listens before it feeds, counts only member gateways, and feeds when it cannot know (a blind C2 is worse than a
doubly fed one)."""
import json
import sys
import types
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "compose"))

from protocols.vendors.random import feed_lease  # noqa: E402
from protocols.vendors.random.feed_lease import SETTLE_S, FeedLease, Leases  # noqa: E402

ROOT = "xx/org/gateway2"


class Session:
    """What the lease uses of a Zenoh session. `see(name)` is another gateway's token."""

    def __init__(self):
        self.tokens, self.watched, self.gone = [], [], []

    def liveliness(self):
        return self

    def _handle(self, what):
        return types.SimpleNamespace(undeclare=lambda: self.gone.append(what))

    def declare_token(self, key):
        self.tokens.append(key)
        return self._handle(key)

    def declare_subscriber(self, key, callback, history):
        assert history is True                          # the tokens that were there first count too
        self.watched.append((key, callback))
        return self._handle(key)

    def see(self, name, alive=True, priority="0100"):
        import zenoh
        key, callback = self.watched[-1]
        callback(types.SimpleNamespace(key_expr=key.replace("*", f"{priority}-{name}"), kind=zenoh.SampleKind.PUT if alive else zenoh.SampleKind.DELETE))


@pytest.fixture
def lease(monkeypatch):
    monkeypatch.setenv("EFDI_LEASE_MEMBERS", "gateway1, Gateway2,gateway3")
    monkeypatch.delenv("C2_FEED_PRIORITY", raising=False)
    clock, session, said = types.SimpleNamespace(t=1000.0), Session(), []
    made = FeedLease(session, ROOT, "tak-1", "gateway2", now=lambda: clock.t, log=lambda text, **_: said.append(text)).start()
    return types.SimpleNamespace(it=made, clock=clock, session=session, said=said)


def test_the_token_and_the_watch_lie_beside_the_roots_of_the_gateways(lease):
    assert lease.session.tokens == ["xx/org/_lease/c2-feeder/tak-1/0100-gateway2"]
    assert lease.session.watched[0][0] == "xx/org/_lease/c2-feeder/tak-1/*"


def test_a_gateway_that_starts_listens_first_and_then_feeds(lease):
    assert lease.it.holding() is False
    lease.clock.t += SETTLE_S - 0.1
    assert lease.it.holding() is False
    lease.clock.t += 0.1
    assert lease.it.holding() is True


def test_the_first_name_feeds_and_the_next_takes_over_when_it_goes(lease):
    lease.clock.t += SETTLE_S
    lease.session.see("gateway3")
    assert lease.it.holding() is True
    lease.session.see("gateway1")
    assert lease.it.holding() is False
    lease.session.see("gateway1", alive=False)
    assert lease.it.holding() is True
    held = [line for line in lease.said if "tak-1" in line and ("holds it" in line)]
    assert [("this gateway" in line, "gateway1" in line) for line in held] == [(True, False), (False, True), (True, False)]       # each change once


@pytest.fixture
def warming(monkeypatch):
    """A pulled feed that starts again: its picture fills only as the sources send again."""
    monkeypatch.setenv("EFDI_LEASE_MEMBERS", "gateway2,gateway3")
    monkeypatch.delenv("C2_FEED_PRIORITY", raising=False)
    clock, session, said = types.SimpleNamespace(t=1000.0), Session(), []
    made = FeedLease(session, ROOT, "hq", "gateway2", now=lambda: clock.t, log=lambda text, **_: said.append(text), warm_s=300).start()
    return types.SimpleNamespace(it=made, clock=clock, session=session, said=said)


def test_a_returning_gateway_leaves_the_feed_to_the_other_until_its_picture_is_whole(warming):
    warming.session.see("gateway3")
    for passed in (0, SETTLE_S, 290 - SETTLE_S):
        warming.clock.t += passed
        assert warming.it.holding() is False and warming.session.tokens == []       # no token: gateway3 goes on feeding
    warming.clock.t += 10
    assert warming.it.holding() is True                                             # at once, with no time when nobody feeds
    assert warming.session.tokens == ["xx/org/_lease/c2-feeder/hq/0100-gateway2"]
    assert warming.it.holding() is True and len(warming.session.tokens) == 1


def test_the_wait_covers_the_slowest_source():
    """The weather forecast is sent once an hour; every other source sends its objects again sooner."""
    from bridges.vendors.meteolt import meteolt_forecast_bridge
    assert feed_lease.WARM_S > meteolt_forecast_bridge.POLL_INTERVAL + 60


def test_a_returning_gateway_feeds_at_once_when_the_other_is_lost_or_not_there(warming):
    assert warming.it.holding() is False
    warming.clock.t += SETTLE_S
    assert warming.it.holding() is True and len(warming.session.tokens) == 1        # alone: half a picture is better than none


def test_a_returning_gateway_takes_over_when_the_other_is_lost_while_it_waits(warming):
    warming.session.see("gateway3")
    warming.clock.t += SETTLE_S + 20
    assert warming.it.holding() is False
    warming.session.see("gateway3", alive=False)
    assert warming.it.holding() is True and len(warming.session.tokens) == 1


def test_a_token_that_cannot_be_declared_later_does_not_stop_the_feed(warming):
    warming.session.declare_token = None
    warming.clock.t += SETTLE_S
    assert warming.it.holding() is True and any("feeding regardless" in line for line in warming.said)
    assert warming.it.holding() is True


def test_a_token_of_a_stranger_does_not_silence_the_feed_and_is_said(lease):
    lease.clock.t += SETTLE_S
    lease.session.see("aaa", priority="0000")
    assert lease.it.holding() is True and any("0000-aaa does not count" in line for line in lease.said)
    lease.said.clear()
    lease.session.see("gateway1")
    lease.session.see("gateway2")
    assert not any("does not count" in line for line in lease.said)


def test_a_new_target_drops_the_old_token_and_does_not_stop_a_running_feed(lease):
    lease.clock.t += SETTLE_S
    assert lease.it.holding() is True
    lease.it.retarget("tak-1")
    assert lease.session.gone == []
    lease.it.retarget("cert-9")
    assert len(lease.session.gone) == 2 and lease.session.tokens[-1].endswith("/cert-9/0100-gateway2")
    assert lease.it.holding() is True
    lease.session.see("gateway1")
    assert lease.it.holding() is False
    lease.it.retarget("cert-10")
    assert lease.it.holding() is True                                              # who fed the old target says nothing about the new one


def test_a_new_target_while_listening_still_listens(lease):
    lease.clock.t += 1
    lease.it.retarget("cert-9")
    lease.clock.t += SETTLE_S - 0.5
    assert lease.it.holding() is False
    lease.clock.t += 0.5
    assert lease.it.holding() is True


def test_a_returning_gateway_that_learns_the_certificate_late_still_leaves_the_feed_to_the_other(warming):
    """The TAK Server answered only after the listening: under its address nobody else was there, under its certificate gateway3 feeds."""
    warming.clock.t += SETTLE_S
    assert warming.it.holding() is True
    warming.it.retarget("cert-9")
    assert warming.it.holding() is True and len(warming.session.tokens) == 1        # it goes on sending, and does not claim the new name yet
    warming.session.see("gateway3")
    assert warming.it.holding() is False
    warming.clock.t += SETTLE_S + 1
    assert warming.it.holding() is False and len(warming.session.tokens) == 1
    warming.clock.t += 300
    assert warming.it.holding() is True and warming.session.tokens[-1].endswith("/cert-9/0100-gateway2")


def test_a_returning_gateway_that_is_alone_claims_the_certificate_after_listening(warming):
    warming.clock.t += SETTLE_S
    assert warming.it.holding() is True
    warming.it.retarget("cert-9")
    warming.clock.t += SETTLE_S
    assert warming.it.holding() is True and warming.session.tokens[-1].endswith("/cert-9/0100-gateway2")


def test_a_returning_gateway_takes_no_source_from_the_other_either(monkeypatch):
    """Measured on two gateways: it took the edges after five seconds and SitaWare after 65 minutes. A feed holds only what its own gateway translates, so SitaWare
    lost the edges for that time."""
    monkeypatch.setenv("EFDI_LEASE_MEMBERS", "gateway2,gateway3")
    session = Session()
    leases = Leases(session, ROOT, log=lambda *_, **__: None, warm_s=300)
    assert leases.holding("xx/unit/a-edge") is False
    session.see("gateway3")
    [one] = leases._leases.values()
    one._started -= SETTLE_S + 1                                                    # that much later
    assert leases.holding("xx/unit/a-edge") is False and session.tokens == []
    one._started -= 300
    assert leases.holding("xx/unit/a-edge") is True


def test_every_turn_waits_the_same_time():
    folder = Path(__file__).resolve().parents[1] / "compose"
    calls = [line for sub in ("bridges", "layers") for file in (folder / sub).rglob("*.py") for line in file.read_text(encoding="utf-8").splitlines() if "Lease(" in line or " Leases(" in line]
    assert len(calls) == 7 and all("warm_s=WARM_S" in line for line in calls), [line.strip() for line in calls if "warm_s=WARM_S" not in line]


def test_without_liveliness_this_gateway_feeds(monkeypatch):
    said = []
    lease = FeedLease(types.SimpleNamespace(), ROOT, "t", "gateway2", log=lambda text, **_: said.append(text)).start()
    assert lease.holding() is True and "feeding regardless" in said[0]
    lease.retarget("other")
    assert lease.holding() is True


@pytest.mark.parametrize("listed,warned", [("gateway1,gateway2", False), ("gateway1,gateway-2", True), ("", False)])
def test_a_gateway_missing_from_its_own_list_is_warned(monkeypatch, tmp_path, listed, warned):
    monkeypatch.setenv("EFDI_LEASE_MEMBERS", listed)
    monkeypatch.setenv("POD_STATE_DIR", str(tmp_path))
    said = []
    FeedLease(Session(), ROOT, "t", "gateway2", log=lambda text, **_: said.append(text)).start()
    assert any(line.startswith("WARNING") for line in said) is warned


def test_the_members_come_from_the_setting_else_from_gateway_sync(monkeypatch, tmp_path, capsys):
    path = tmp_path / "zenoh" / "gateway-sync.json"
    monkeypatch.delenv("EFDI_GATEWAY_SYNC_PATH", raising=False)
    monkeypatch.setenv("EFDI_LEASE_MEMBERS", " ")
    monkeypatch.setenv("POD_STATE_DIR", str(tmp_path))
    assert feed_lease.members() is None
    path.parent.mkdir()
    path.write_text(json.dumps({"members": [{"name": "Gateway1"}, "junk", {"name": "gateway2"}]}))
    assert feed_lease.members() == {"gateway1", "gateway2"}
    path.write_text("{}")
    assert feed_lease.members() == set()
    path.write_text("{broken")
    assert feed_lease.members() is None and "cannot read the member list" in capsys.readouterr().out
    monkeypatch.setenv("EFDI_LEASE_MEMBERS", "A, b,")
    assert feed_lease.members() == {"a", "b"}


def test_every_source_has_its_own_lease_and_keeps_it(monkeypatch):
    monkeypatch.setenv("EFDI_LEASE_MEMBERS", "gateway2")
    session = Session()
    leases = Leases(session, "/" + ROOT + "/", log=lambda *_, **__: None)
    assert leases.holding("xx/unit/a-edge/") is False and leases.holding("xx/unit/a-edge") is False and leases.holding("xx/unit/b-edge") is False
    assert session.tokens == [f"xx/org/_lease/translate/xx-unit-{edge}-edge/0100-gateway2" for edge in ("a", "b")]
