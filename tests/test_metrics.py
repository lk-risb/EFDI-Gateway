"""Prometheus text output."""

import os
import pathlib
import sys

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1] / "compose" / "zenoh-admin"))
for k, v in (("ZENOH_ADMIN_DB_USER", "test"), ("ZENOH_ADMIN_DB_PASSWORD", "test"), ("ZENOH_ADMIN_SECRET_KEY", "test-secret"), ("PARTNER_NAMESPACE", "hq")):
    os.environ.setdefault(k, v)
from api import metrics  # noqa: E402


def test_render_has_counters_labels_and_optional_signer_gauge():
    text = metrics.render({"asterix": {"bytes_in": 10, "frames_in": 2}, 'egress-tak"x': {"bytes_out": 7, "frames_out": 1}},
                          {"eth0": (100, 40), "wt0": (5, 3)}, {"sda": 4096}, 12.5)
    assert 'efdi_payload_bytes_total{direction="in",source="asterix"} 10' in text
    assert 'efdi_payload_bytes_total{direction="out",source="tak\\"x"} 7' in text
    assert 'efdi_network_bytes_total{direction="in"} 105' in text and 'efdi_network_bytes_total{direction="out"} 43' in text
    assert "efdi_disk_written_bytes_total 4096" in text and "efdi_policy_signer_days_left 12.5" in text
    assert "signer_days_left" not in metrics.render({}, {}, {}, None)
