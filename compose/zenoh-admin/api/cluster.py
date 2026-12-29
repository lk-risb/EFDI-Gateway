"""Kubernetes cluster view (read only). The cluster is not wired in yet: this answers "not connected" so the WebUI can show
the Cluster section's empty state. A real client (a read-only service account, no access to Secrets) comes with the cluster."""

from __future__ import annotations

from fastapi import APIRouter, Depends

from .deps import require_role

router = APIRouter(prefix="/api/cluster", tags=["cluster"])


@router.get("")
async def get_cluster(_=Depends(require_role("readonly", "admin", "superadmin"))):
    return {
        "connected": False,
        "reason": "No cluster is connected to this console yet.",
        "nodes": [],
        "applications": [],
        "pods": {"running": 0, "failing": 0},
    }
