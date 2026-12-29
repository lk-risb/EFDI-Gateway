"""The names of the edge routers that the operator's git lets in go onto the Edge routers list by themselves (api/edges_from_git.py)."""
import asyncio
import json
import os
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "compose" / "zenoh-admin"))
os.environ.setdefault("ZENOH_ADMIN_DB_USER", "test")
os.environ.setdefault("ZENOH_ADMIN_DB_PASSWORD", "test")
os.environ.setdefault("ZENOH_ADMIN_SECRET_KEY", "test-secret")

from fastapi import HTTPException  # noqa: E402

from api import config, edge_removal, edges_from_git, fleet_pending, fleet_registry, gateway_sync, router_config  # noqa: E402


class Db:
    async def __aenter__(self):
        return self

    async def __aexit__(self, *_):
        return False


@pytest.fixture
def gateway(monkeypatch, tmp_path):
    """A gateway with the real router config on disk. put_config writes it without a router; `git(names)` is the file from the host program."""
    monkeypatch.setattr(router_config, "TEMPLATE_PATH", str(ROOT / "examples" / "zenoh-router.json5.tmpl"))
    monkeypatch.setattr(router_config, "CONFIG_PATH", str(tmp_path / "config.json5"))
    for name in ("PREFIX_FILE", "DATA_PREFIX_FILE"):
        monkeypatch.setattr(router_config, name, str(tmp_path / name))
        (tmp_path / name).write_text("XX/ORG\n")
    monkeypatch.setattr(edges_from_git, "WANTED", tmp_path / "edges-from-git.json")
    monkeypatch.setattr(edges_from_git, "TAKEN", tmp_path / "edges-from-git.taken.json")
    monkeypatch.setattr(gateway_sync, "STATE_PATH", tmp_path / "gateway-sync.json")
    monkeypatch.setattr(edges_from_git, "SessionLocal", Db)
    monkeypatch.setitem(gateway_sync._WRITES, "active", 0)

    class World:
        applied, audit, revoked, broken, now = [], [], set(), None, 1000.0

        def save(self, *roots):
            fields = router_config.ConfigFields(mtls_port=7447, local_tcp_port=7448, fabric_endpoint="", fabric_endpoints=[], fabric_tls_profile="efdi", partner_namespace="gateway1",
                                                inbound_namespace="XX/CMD", namespace_prefix="XX/ORG", publish_prefix="XX/ORG", verify_name_on_connect=False,
                                                plugins_loading_enabled=False, trusted_peers=["swarm1"], edge_routers=list(roots))
            Path(router_config.CONFIG_PATH).write_text(router_config.render(edge_removal.with_removed(fields)))

        def git(self, names):
            edges_from_git.WANTED.write_text(names if isinstance(names, str) else json.dumps(names))
            self.round()

        def round(self):
            asyncio.run(edges_from_git.take(self.now))

        listed = property(lambda self: router_config.read_fields().edge_routers)
        said = property(lambda self: json.loads(edges_from_git.TAKEN.read_text()))
    world = World()
    world.applied, world.audit = [], []

    async def put_config(fields, db, actor):
        assert actor.id is None and gateway_sync._APPLYING      # no person did it, and no save of a person runs over it
        world.applied.append(fields.edge_routers)
        if world.broken:
            raise world.broken
        Path(router_config.CONFIG_PATH).write_text(router_config.render(edge_removal.with_removed(fields)))
        return {"status": "applied"}

    async def write_audit(db, user, action, detail=None):
        world.audit.append((user, action, detail))

    async def revoked_names():
        return world.revoked
    monkeypatch.setattr(config, "put_config", put_config)
    monkeypatch.setattr(edges_from_git, "write_audit", write_audit)
    monkeypatch.setattr(fleet_registry, "revoked_names", revoked_names)
    world.save("XX/ORG/byhand-edge", "XX/ORG/inter1/radar-edge")
    yield world
    assert not gateway_sync._APPLYING


BY_HAND = ["XX/ORG/byhand-edge", "XX/ORG/inter1/radar-edge"]


def test_new_names_come_onto_the_list_in_one_apply_and_a_second_look_does_nothing(gateway):
    gateway.git(["a-edge", "b-edge"])
    assert sorted(gateway.listed) == sorted([*BY_HAND, "XX/ORG/a-edge", "XX/ORG/b-edge"]) and len(gateway.applied) == 1
    assert gateway.audit == [(None, "edges_from_git", "on the list: a-edge, b-edge")]
    assert gateway.said["names"] == ["a-edge", "b-edge"] and not gateway.said["problem"] and not gateway.said["left_out"]
    before = edges_from_git.TAKEN.stat().st_mtime_ns
    gateway.round()
    assert len(gateway.applied) == 1 and edges_from_git.TAKEN.stat().st_mtime_ns == before


def test_a_name_that_left_is_taken_off_and_the_ones_approved_by_hand_stay(gateway):
    gateway.git(["a-edge", "b-edge"])
    gateway.git(["b-edge"])
    assert sorted(gateway.listed) == sorted([*BY_HAND, "XX/ORG/b-edge"]) and gateway.audit[-1][2] == "off the list: a-edge"
    assert router_config.read_fields().removed_edges == ["XX/ORG/a-edge"]      # so it is told to stop, like one that a person removes
    gateway.git([])
    assert sorted(gateway.listed) == sorted(BY_HAND)
    gateway.git(["a-edge"])      # a line that comes back
    assert "XX/ORG/a-edge" in gateway.listed and router_config.read_fields().removed_edges == ["XX/ORG/b-edge"]


def test_no_list_and_an_equal_list_restart_nothing(gateway):
    gateway.round()
    assert not gateway.applied and not edges_from_git.TAKEN.exists()
    gateway.git([])
    assert not gateway.applied and gateway.said["names"] == []


def test_one_that_is_listed_already_is_only_remembered_and_follows_git_from_then_on(gateway):
    """Another gateway's settings can bring the entry before the list comes here: it must not look like one approved by hand."""
    gateway.git(["ByHand-edge"])
    assert not gateway.applied and gateway.said["names"] == ["ByHand-edge"]
    gateway.git([])
    assert gateway.listed == ["XX/ORG/inter1/radar-edge"]


def test_what_a_person_cut_here_does_not_come_back_and_the_console_says_so(gateway):
    gateway.git(["a-edge", "b-edge"])
    gateway.save(*BY_HAND, "XX/ORG/b-edge")
    gateway.round()
    gateway.git(["a-edge", "b-edge", "c-edge"])
    assert sorted(gateway.listed) == sorted([*BY_HAND, "XX/ORG/b-edge", "XX/ORG/c-edge"])
    assert gateway.said["left_out"] == ["a-edge"] and "a-edge" in fleet_pending.console_problems()[0]


def test_a_revoked_router_is_never_added(gateway):
    gateway.revoked = {"a-edge"}
    gateway.git(["A-edge"])
    assert not gateway.applied and gateway.said["left_out"] == ["A-edge"]


@pytest.mark.parametrize("names", ['{"a-edge": 1}', "[1]", "[", '["a"]', '["XX/OTHER/a-edge"]', '["inter1/a-edge"]', '["a-edge\\n"]', '["*-edge"]', '["-edge"]', '["a-edge", "A-edge"]', '["a edge-edge"]', '["../a-edge"]',
                                   json.dumps(["x" * 60 + "-edge"])])
def test_a_bad_name_changes_nothing_and_is_said(gateway, names):
    gateway.git(["b-edge"])
    gateway.git(names)
    assert len(gateway.applied) == 1 and "XX/ORG/b-edge" in gateway.listed
    assert gateway.said["names"] == ["b-edge"] and gateway.said["problem"] and fleet_pending.console_problems()
    gateway.git(["b-edge"])
    assert not gateway.said["problem"] and not fleet_pending.console_problems()


def test_a_failed_apply_is_not_tried_at_every_round(gateway):
    """Each try restarts the router, and once more for the way back."""
    gateway.broken = HTTPException(status_code=409, detail="router did not re-establish a remote management link after restart")
    gateway.git(["a-edge"])
    gateway.round()
    assert len(gateway.applied) == 1 and "management link" in gateway.said["problem"] and gateway.said["names"] == []
    gateway.now += gateway_sync.RETRY_S + 1
    gateway.round()
    gateway.now += gateway_sync.RETRY_S + 1
    gateway.round()
    assert len(gateway.applied) == 2      # the second wait is twice as long
    gateway.broken = None
    gateway.git(["a-edge", "b-edge"])     # another list is tried at once
    assert "XX/ORG/a-edge" in gateway.listed and set(gateway.said) == {"names", "left_out", "problem"}


def test_it_waits_while_a_person_saves_or_the_gateway_joins_a_group(gateway):
    gateway_sync._WRITES["active"] = 1
    gateway.git(["a-edge"])
    assert not gateway.applied and not edges_from_git.TAKEN.exists()
    gateway_sync._WRITES["active"] = 0
    gateway_sync.STATE_PATH.write_text(json.dumps({"joining": True}))
    gateway.round()
    assert not gateway.applied
    gateway_sync.STATE_PATH.unlink()
    gateway.round()
    assert len(gateway.applied) == 1


def test_a_gateway_without_a_router_config_waits(gateway):
    Path(router_config.CONFIG_PATH).write_text("{}")
    gateway.git(["a-edge"])
    assert not gateway.applied and gateway.said["problem"] and gateway.said["names"] == []


def test_the_loop_looks_also_when_there_is_no_other_gateway(monkeypatch):
    seen = []

    async def take():
        seen.append("take")

    async def sleep(_):
        if seen:
            raise asyncio.CancelledError
    monkeypatch.setattr(edges_from_git, "take", take)
    monkeypatch.setattr(gateway_sync, "read_state", dict)
    monkeypatch.setattr(gateway_sync.asyncio, "sleep", sleep)
    with pytest.raises(asyncio.CancelledError):
        asyncio.run(gateway_sync.run_gateway_sync())
    assert seen == ["take"]


def test_two_gateways_that_take_the_same_list_do_not_restart_each_other():
    """Both have the entry from git; the shared settings then say the same, so the router of neither is touched again."""
    base = {"members": [], "config": {"edge_routers": ["XX/ORG/byhand-edge"], "partners": [], "share_keys": []}, "release_rules": [], "signers": "", "endpoints": {"tak": []},
            "intent": {"version": 1, "settings": {}, "release": None, "canaries": [], "wave_pct": 10, "min_confirm_pct": 50}}
    both = {**base, "config": {"edge_routers": ["XX/ORG/a-edge", "XX/ORG/byhand-edge"], "partners": [], "share_keys": []}}
    merged, lost = gateway_sync.merge(gateway_sync.prints(base), both, both)
    assert merged["config"] == both["config"] and not lost
    # one of them took a removal, the other did not see it yet: the removal wins, whoever has the newer document
    for mine, theirs in ((base, both), (both, base)):
        assert gateway_sync.merge(gateway_sync.prints(both), mine, theirs)[0]["config"] == base["config"]
