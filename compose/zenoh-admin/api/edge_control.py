"""Send a signed command to an EFDI-Edge router over Zenoh and return what it answered.

The command is signed with this pod's own certificate (the one the edge already trusts through the EFDI CA).
The edge's edge_control service verifies the signature and chain, the target, the age and the counter, and
runs only its own list of actions (status, restart, config, exec, reboot, logs, update, os_update). See signed_command.py.
"""

import asyncio
import json
import os
import queue
import re
import time

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy.ext.asyncio import AsyncSession

from protocols.vendors.random import edge_commands

from .db import get_db
from .certs_bootstrap import _OWN_CERT_DIR, _ROUTER_TLS_DIR
from .deps import require_role, write_audit
from .local_zenoh import open_local_session
from .router_access import identity
from .signed_command import sign

router = APIRouter(prefix="/api/edge-control", tags=["edge-control"])
_superadmin = require_role("superadmin")

_TARGET_RE = re.compile(r"^[A-Za-z0-9._-]+(/[A-Za-z0-9._-]+)*$")
_ACTIONS, SINGLE_ROUTER_ONLY = edge_commands.ACTIONS, edge_commands.SINGLE_ROUTER_ONLY
_KEY_RE, _TAG_RE = edge_commands.KEY_RE, edge_commands.TAG_RE
# A restart stops and starts services on the router (up to 120 s there), an update only starts detached and answers at once (the result is read with status).
# exec is given its own time limit plus ten seconds (see wait_seconds).
_ANSWER_WAIT_S = {"status": 20, "restart": 150, "config": 20, "reboot": 20, "restart_pod": 20, "logs": 20, "update": 30, "os_update": 30, "self_destruct": 30, "exec": 70}


HOLD_WAIT_S = 4


def wait_seconds(action: str, args: dict) -> int:
    if action == "exec" and isinstance(args.get("timeout_s"), (int, float)) and not isinstance(args.get("timeout_s"), bool):
        return int(min(edge_commands.TIMEOUT_MAX_S, max(edge_commands.TIMEOUT_MIN_S, args["timeout_s"]))) + 10
    return _ANSWER_WAIT_S[action]


def validate_args(action: str, args: dict) -> None:
    """Raise ValueError (with the reason) when the arguments cannot be right for the action. The edge checks again; this only saves the round trip."""
    edge_commands.validate(action, args)


class EdgeCommand(BaseModel):
    target: str = Field(..., max_length=200, description="The edge router's namespace, e.g. XX/UNIT/SITE-A-EDGE")
    action: str
    args: dict = Field(default_factory=dict)


def _identity() -> tuple[bytes, bytes]:
    """The pod's own key and certificate chain: the client identity under EFDI_CERT_DIR if there is one, else the router's pod-key/pod-cert."""
    name = os.environ.get("PARTNER_NAMESPACE", "")
    candidates = [
        (os.path.join(_OWN_CERT_DIR, name + "-key.pem"), os.path.join(_OWN_CERT_DIR, name + "-cert.pem")),
        (os.path.join(_ROUTER_TLS_DIR, "pod-key.pem"), os.path.join(_ROUTER_TLS_DIR, "pod-cert.pem")),
    ]
    for key_path, cert_path in candidates:
        if os.path.isfile(key_path) and os.path.isfile(cert_path):
            with open(key_path, "rb") as key, open(cert_path, "rb") as cert:
                return key.read(), cert.read()
    raise HTTPException(status_code=503, detail="This pod has no signing identity yet (looked in " + ", ".join(os.path.dirname(c[0]) for c in candidates) + ")")


def _send(target: str, envelope: dict, counter: int, wait: float) -> dict | None:
    """Publish the command and wait for the edge's answer with the same counter; None if it never answers."""
    answers: queue.Queue = queue.Queue()

    def on_answer(sample):
        try:
            record = json.loads(sample.payload.to_bytes())
        except ValueError:
            return
        # A refused command has no counter in the answer, so any refusal in the window counts too.
        if record.get("counter") == counter or "refused" in record:
            answers.put(record)

    session = open_local_session()
    try:
        subscriber = session.declare_subscriber(f"{target}/ctl/status", on_answer)
        session.put(f"{target}/ctl/cmd", json.dumps(envelope).encode())
        try:
            return answers.get(timeout=wait)
        except queue.Empty:
            return None
        finally:
            subscriber.undeclare()
    finally:
        session.close()


def _with_skew_hint(answer: dict) -> dict:
    """An edge release that predates an action answers "unknown action"; say so, so the operator updates the edge instead of retrying."""
    if str(answer.get("error", "")).startswith("unknown action"):
        return {**answer, "hint": "This edge release does not know the action. Update the edge (its status shows the version), then try again."}
    return answer


async def _sign_and_send(target: str, action: str, args: dict, wait: float) -> dict | None:
    key_pem, chain_pem = _identity()
    counter = int(time.time() * 1000)
    envelope = sign({"action": action, "args": args, "target": target, "issued_at": time.time(), "counter": counter}, key_pem, chain_pem)
    return await asyncio.to_thread(_send, target, envelope, counter, wait)


async def send_hold(target: str) -> dict | None:
    """Tell a router that was removed to stop (edge_removal.py). Not among the commands a person can send: on a listed router the next status would undo it."""
    return await _sign_and_send(target, "hold", {}, HOLD_WAIT_S)


async def send_signed(target: str, action: str, args: dict) -> dict | None:
    """Validate, sign and send one command; the edge's answer, or None when it never answered. Raises ValueError on bad input, HTTPException 503 without an identity."""
    if not _TARGET_RE.fullmatch(target) or ".." in target.split("/"):
        raise ValueError("target is not a valid namespace")
    validate_args(action, args)
    from . import edge_removal, fleet_mock
    if edge_removal.is_removed(target):
        raise ValueError(f"{target} was removed from the Edge routers list, and any command would let it send again")
    if fleet_mock.enabled():                                   # rehearsal fleet (EFDI_FLEET_MOCK): no Zenoh, no signing identity needed
        return await fleet_mock.handle(target, action, args)
    started = time.monotonic()
    answer = await _sign_and_send(target, action, args, wait_seconds(action, args))
    if answer is not None and action in ("status", "config"):      # a quick query: its round trip is the control path's latency (restart/update wait on the work itself)
        from . import latency
        latency.record("edge-cmd:" + target.rsplit("/", 1)[-1][:64], time.monotonic() - started)
    return answer


@router.post("/send")
async def send_command(body: EdgeCommand, actor=Depends(_superadmin), db: AsyncSession = Depends(get_db)):
    try:
        validate_args(body.action, body.args)
        if not _TARGET_RE.fullmatch(body.target) or ".." in body.target.split("/"):
            raise ValueError("target is not a valid namespace")
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    from .edge_removal import is_removed
    from .fleet_registry import is_revoked
    if is_removed(body.target) or await is_revoked(db, identity(body.target)):
        raise HTTPException(status_code=409, detail=f"{body.target} was removed or revoked, and any command would let it send again. Approve it first; a revoked name is final.")
    await write_audit(db, actor.id, "edge_command_sent", f"target={body.target} action={body.action} args={json.dumps(body.args)[:200]}")
    answer = await send_signed(body.target, body.action, body.args)
    if answer is None:
        await write_audit(db, actor.id, "edge_command_no_answer", f"target={body.target} action={body.action}")
        raise HTTPException(status_code=504, detail=f"No answer from {body.target} within {wait_seconds(body.action, body.args)} s. Is it connected and running edge-control?")
    await write_audit(db, actor.id, "edge_command_answered", f"target={body.target} action={body.action} ok={answer.get('ok')} refused={str(answer.get('refused', ''))[:120]}")
    return _with_skew_hint(answer)
