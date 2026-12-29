"""The router config's HTTP routes (Router settings page). Settings and file: router_config.py. Access rules: router_access.py. Activation:
router_apply.py."""

import asyncio
import hashlib
import logging
import os
import time

import json5
from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy.ext.asyncio import AsyncSession

from . import edge_removal, router_config
from .config_revisions import create_revision, set_revision_state
from .db import get_db
from .deps import require_role, write_audit
from .router_access import behind, partner_agreement, partner_ca_warnings, refuse_if_required, strict_warnings, upstream_limit_effects
from .router_apply import apply_rendered_config, requires_remote_link, validate_rendered_config
from .router_config import ConfigFields
from .save_guard import unchanged_since_load, version_of

logger = logging.getLogger(__name__)
router = APIRouter(prefix="/api/config", tags=["config"])


class RenderedConfigRequest(BaseModel):
    rendered: str = Field(min_length=1, max_length=512_000)


_FABRIC_PRESET_DEFAULT_LABELS = {
    "EFDI_LOCAL_FABRIC": "Local fabric",
}


def _fabric_presets() -> list[dict[str, object]]:
    presets: list[dict[str, object]] = []
    for env_prefix in ("EFDI_LOCAL_FABRIC",):
        raw = os.environ.get(f"{env_prefix}_ENDPOINTS", "[]")
        try:
            endpoints = json5.loads(raw)
        except ValueError as exc:
            raise HTTPException(
                status_code=500,
                detail=f"{env_prefix}_ENDPOINTS is not a JSON array: {exc}",
            ) from exc
        if not isinstance(endpoints, list) or any(not isinstance(item, str) for item in endpoints):
            raise HTTPException(
                status_code=500,
                detail=f"{env_prefix}_ENDPOINTS must be a JSON array of endpoint strings",
            )
        if not endpoints:
            continue
        try:
            profile = router_config.tls_profile_name(os.environ.get(f"{env_prefix}_PROFILE", "efdi"))
        except ValueError as exc:
            raise HTTPException(
                status_code=500,
                detail=f"{env_prefix}_PROFILE names an unknown TLS profile",
            ) from exc
        ConfigFields.check_safe_endpoints(endpoints)
        presets.append(
            {
                "label": os.environ.get(
                    f"{env_prefix}_LABEL", _FABRIC_PRESET_DEFAULT_LABELS[env_prefix]
                ),
                "endpoints": endpoints,
                "profile": profile,
            }
        )
    return presets


def _live_text() -> str:
    """The router config as a save would replace it."""
    if not os.path.isfile(router_config.CONFIG_PATH):
        raise HTTPException(status_code=404, detail=f"Config file not found at {router_config.CONFIG_PATH}")
    return router_config.read_text()


@router.get("")
async def get_config(_=Depends(require_role("admin", "superadmin"))):
    if not os.path.isfile(router_config.CONFIG_PATH):
        raise HTTPException(status_code=404, detail=f"Config file not found at {router_config.CONFIG_PATH}")
    raw = router_config.read_text()
    common = {
        "path": router_config.CONFIG_PATH,
        "loaded_version": version_of(raw),
        "fabric_presets": _fabric_presets(),
        "tls_profiles": {
            name: profile["label"] for name, profile in router_config.TLS_PROFILES.items()
        },
        # Lets the UI build tcp:// endpoint strings instead of tls:// for the
        # one profile with no cert material at all ("plaintext") —
        # without this the endpoint editor has no way to know which profile
        # that is and would keep hardcoding tls:// regardless of selection.
        "plaintext_tls_profiles": [
            name for name, profile in router_config.TLS_PROFILES.items() if profile.get("plaintext")
        ],
    }
    if router_config.is_bootstrap(raw):
        return {"bootstrap": True, "fields": None, **common}
    try:
        fields = router_config.extract(raw)
    except (ValueError, KeyError, TypeError, IndexError) as exc:
        raise HTTPException(status_code=500, detail=f"Could not parse current config: {exc}")
    return {"bootstrap": False, "fields": fields, **common}


@router.get("/partners/agreement")
async def get_partner_agreement(_=Depends(require_role("admin", "superadmin"))):
    if not os.path.isfile(router_config.CONFIG_PATH):
        raise HTTPException(status_code=404, detail=f"Config file not found at {router_config.CONFIG_PATH}")
    raw = router_config.read_text()
    if router_config.is_bootstrap(raw):
        raise HTTPException(status_code=409, detail="No secured config yet")
    return partner_agreement(router_config.extract(raw))


@router.get("/rendered")
async def get_rendered_config(_=Depends(require_role("admin", "superadmin"))):
    if not os.path.isfile(router_config.CONFIG_PATH):
        raise HTTPException(status_code=404, detail=f"Config file not found at {router_config.CONFIG_PATH}")
    try:
        rendered = router_config.read_text()
    except OSError as exc:
        raise HTTPException(status_code=500, detail=f"Could not read current config: {exc}") from exc
    return {"rendered": rendered, "path": router_config.CONFIG_PATH, "loaded_version": version_of(rendered)}


@router.post("/render")
async def render_config(fields: ConfigFields, _=Depends(require_role("admin", "superadmin"))):
    return {"rendered": router_config.render(edge_removal.with_removed(fields))}


@router.post("/validate")
async def validate_config(
    fields: ConfigFields,
    _=Depends(require_role("superadmin")),
):
    refuse_if_required(fields)
    fields = edge_removal.with_removed(fields)
    rendered = router_config.render(fields)
    valid, detail = validate_rendered_config(rendered)
    if not valid:
        raise HTTPException(status_code=422, detail=detail)
    from . import access_tools
    return {"valid": True, "detail": detail, "warnings": strict_warnings(fields) + partner_ca_warnings(fields) + access_tools.exception_warnings(fields),
            "upstream_effects": upstream_limit_effects(fields), "changes": access_tools.changes_for(fields)}


def _refuse_behind_while_a_member_is_old(fields: ConfigFields) -> None:
    """A new router behind a T2 goes to every member gateway with the list, so each must know what it is."""
    try:
        listed = set(router_config.read_fields().edge_routers)
    except (OSError, ValueError, KeyError, TypeError, IndexError):
        listed = set()
    if not any(behind(root) and root not in listed for root in fields.edge_routers):
        return
    from .gateway_sync import members_without_behind
    old = members_without_behind()
    if old:
        raise HTTPException(status_code=409, detail="A router behind a T2 cannot be listed yet: {} has not reported a version that knows such routers. "
                                                    "Update it and wait for the next sync round, or remove it from Gateway Sync.".format(", ".join(old)))


@router.put("", dependencies=[Depends(unchanged_since_load(_live_text))])
async def put_config(
    fields: ConfigFields,
    db: AsyncSession = Depends(get_db),
    actor=Depends(require_role("superadmin")),
):
    refuse_if_required(fields)
    _refuse_behind_while_a_member_is_old(fields)
    from . import access_tools, fleet_inventory
    fields = edge_removal.with_removed(fields)
    changes = access_tools.changes_for(fields)      # against the config that runs now, before it is replaced
    rendered = router_config.render(fields)
    replaced = version_of(router_config.read_text()) if os.path.isfile(router_config.CONFIG_PATH) else ""
    version = int(time.time() * 1000)
    revision = await create_revision(
        db,
        target_namespace=fields.partner_namespace,
        version=version,
        source="local",
        state="validating",
        config_sha256=hashlib.sha256(rendered.encode()).hexdigest(),
        created_by=actor.id,
    )
    try:
        result = await asyncio.to_thread(
            apply_rendered_config,
            rendered,
            fields,
            restart_native=True,
            preserve_management=requires_remote_link(fields),
        )
    except Exception as exc:
        logger.exception("apply_rendered_config crashed applying config for %s", fields.partner_namespace)
        await set_revision_state(db, revision, "failed", str(exc))
        raise HTTPException(status_code=500, detail=f"Unexpected error applying config: {exc}") from exc
    await set_revision_state(db, revision, result["status"], result.get("error"))

    await write_audit(
        db,
        actor.id,
        "update_zenoh_config",
        f"status={result['status']}"
        + (", WARNING: edge routers listed but Trusted peers empty" if strict_warnings(fields) else "")
        + (", widening: " + "; ".join(changes["widening"])[:300] if changes["widening"] else "")
        + (", narrowing: " + "; ".join(changes["narrowing"])[:300] if changes["narrowing"] else "")
        + (f", error={result['error']}" if result.get("error") else "")
        + (", native processes restarted"
           if result["native_process_restart_required"] and not result["native_process_restart_failures"]
           else ", native process restart failures: " + "; ".join(result["native_process_restart_failures"])
           if result["native_process_restart_failures"] else ""),
    )

    if result["status"] in {"rejected", "rolled_back", "failed"}:
        status_code = (
            422
            if result["status"] == "rejected"
            else 409
            if result["status"] == "rolled_back"
            else 500
        )
        raise HTTPException(status_code=status_code, detail=result["error"])
    fleet_inventory.ask_now()      # a new router gets its first command, a removed one its hold
    return {**result, "version": version, "revision_id": revision.id,
            "loaded_version": version_of(rendered), "replaced_version": replaced,
            "warnings": strict_warnings(fields) + partner_ca_warnings(fields) + access_tools.exception_warnings(fields),
            "upstream_effects": upstream_limit_effects(fields), "changes": changes}


@router.put("/rendered", dependencies=[Depends(unchanged_since_load(_live_text))])
async def put_rendered_config(
    body: RenderedConfigRequest,
    db: AsyncSession = Depends(get_db),
    actor=Depends(require_role("superadmin")),
):
    try:
        fields = router_config.extract(body.rendered)
    except (ValueError, KeyError, TypeError, IndexError) as exc:
        raise HTTPException(status_code=400, detail=f"Could not parse rendered config: {exc}") from exc
    forgotten = [root for root in edge_removal.with_removed(fields).removed_edges if root not in fields.removed_edges]
    if forgotten:
        raise HTTPException(status_code=409, detail="This text drops {} without the order to stop sending. Remove an edge router on the Edge routers list, "
                                                    "and keep the pod-removed rules in the text.".format(", ".join(forgotten)[:400]))

    version = int(time.time() * 1000)
    revision = await create_revision(
        db,
        target_namespace=fields.partner_namespace,
        version=version,
        source="raw",
        state="validating",
        config_sha256=hashlib.sha256(body.rendered.encode()).hexdigest(),
        created_by=actor.id,
    )
    try:
        result = await asyncio.to_thread(
            apply_rendered_config,
            body.rendered,
            fields,
            restart_native=True,
        )
    except Exception as exc:
        logger.exception("apply_rendered_config crashed applying raw config for %s", fields.partner_namespace)
        await set_revision_state(db, revision, "failed", str(exc))
        raise HTTPException(status_code=500, detail=f"Unexpected error applying config: {exc}") from exc
    await set_revision_state(db, revision, result["status"], result.get("error"))

    await write_audit(
        db,
        actor.id,
        "update_zenoh_config_raw",
        f"status={result['status']}"
        + (f", error={result['error']}" if result.get("error") else "")
        + (", native processes restarted"
           if result["native_process_restart_required"] and not result["native_process_restart_failures"]
           else ", native process restart failures: " + "; ".join(result["native_process_restart_failures"])
           if result["native_process_restart_failures"] else ""),
    )

    if result["status"] in {"rejected", "failed"}:
        raise HTTPException(status_code=422 if result["status"] == "rejected" else 500, detail=result["error"])
    from . import fleet_inventory
    fleet_inventory.ask_now()
    return {**result, "version": version, "revision_id": revision.id}
