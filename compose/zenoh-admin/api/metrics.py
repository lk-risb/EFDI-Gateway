"""Prometheus text metrics for the gateway: GET /api/metrics (any signed-in role; scrape with a read-only user's token).

Counters since the process or the host started, so a scraper takes rates:
  efdi_payload_bytes_total / efdi_payload_messages_total{direction,source}  what EFDI received and published (data_stats)
  efdi_network_bytes_total{direction}                                       host network cards, loopback and container interfaces left out
  efdi_disk_written_bytes_total                                             physical disks
  efdi_samples_missed_total{source}                                         samples a subscription knows it lost and could not recover
  efdi_policy_signer_days_left                                              days until the policy signer ends (absent when unknown)
"""

from pathlib import Path

from fastapi import APIRouter, Depends, Response

from .data_stats import _read_missed, _read_snapshots
from .data_volume import read_disks, read_nics
from .deps import require_role
from .pki import _policy_signer_expiry

router = APIRouter(prefix="/api/metrics", tags=["metrics"])


def _read(path: str) -> str:
    try:
        return Path(path).read_text()
    except OSError:
        return ""


def _label(value: str) -> str:
    return value.replace("\\", "\\\\").replace('"', '\\"').replace("\n", " ")


def render(snapshots: dict, nics: dict, disks: dict, signer_days, missed: dict | None = None) -> str:
    lines = [
        "# TYPE efdi_payload_bytes_total counter",
        "# TYPE efdi_payload_messages_total counter",
    ]
    for key, snap in sorted(snapshots.items()):
        outbound = key.startswith("egress-")
        direction = "out" if outbound else "in"
        source = _label(key.removeprefix("egress-"))
        lines.append('efdi_payload_bytes_total{{direction="{}",source="{}"}} {}'.format(direction, source, int(snap.get("bytes_out" if outbound else "bytes_in", 0))))
        lines.append('efdi_payload_messages_total{{direction="{}",source="{}"}} {}'.format(direction, source, int(snap.get("frames_out" if outbound else "frames_in", 0))))
    lines += [
        "# TYPE efdi_network_bytes_total counter",
        'efdi_network_bytes_total{{direction="in"}} {}'.format(sum(v[0] for v in nics.values())),
        'efdi_network_bytes_total{{direction="out"}} {}'.format(sum(v[1] for v in nics.values())),
        "# TYPE efdi_disk_written_bytes_total counter",
        "efdi_disk_written_bytes_total {}".format(sum(disks.values())),
    ]
    if missed:
        lines.append("# TYPE efdi_samples_missed_total counter")
        for key, snap in sorted(missed.items()):
            lines.append('efdi_samples_missed_total{{source="{}"}} {}'.format(_label(key), int(snap.get("samples_missed", 0))))
    if signer_days is not None:
        lines += ["# TYPE efdi_policy_signer_days_left gauge", "efdi_policy_signer_days_left {}".format(signer_days)]
    return "\n".join(lines) + "\n"


@router.get("")
async def metrics(_=Depends(require_role("readonly", "admin", "superadmin"))):
    text = render(_read_snapshots(), read_nics(_read("/proc/net/dev")), read_disks(_read("/proc/diskstats")), _policy_signer_expiry()["days_left"], _read_missed())
    return Response(text, media_type="text/plain; version=0.0.4")
