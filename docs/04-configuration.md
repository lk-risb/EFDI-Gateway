# 04 — Configuration

Settings are in `compose/.env` (template: `compose/.env.example`). The console changes most of them ([12](12-zenoh-admin-gui.md)).
Never commit `.env`. `start.sh` names wrong values (`EFDI_CONFIG_STRICT=1` stops the start).

## Main settings

| Setting | Meaning |
|---|---|
| `POD_STATE_DIR` | Logs, PID files, router config and certificates |
| `BUNDLE_DIR` | Certificate folder |
| `EFDI_DB_DATA_DIR` | Console database, default `<POD_STATE_DIR>/zenoh-admin/postgres` |
| `PARTNER_NAMESPACE`, `NAMESPACE_PREFIX` | Root of this gateway's Zenoh keys, set on the Router settings page |
| `ZENOH_LOCAL_ENDPOINT` | Local router for host processes, default `tcp/127.0.0.1:7448` |
| `EFDI_OVERLAY` | `netbird`, `tailscale` or `none` |
| `EFDI_DISABLED_SERVICES` | Services that never start, space or comma separated |

## ASTERIX

| Setting | Meaning |
|---|---|
| `CAT<N>_PORT` | Port of the decoder for category N. UDP, or TCP with `CAT<N>_TCP=1` |
| `CAT62_HOST`, `CAT62_UDP=1` | CAT-062 by TCP connect, or UDP |
| `ASTERIX_ZENOH_UPSTREAM_ENDPOINT`, `ASTERIX_ZENOH_UPSTREAM_ROOT` | Read raw ASTERIX from other routers. Every router on the list **Edge routers** is read; the root adds others, comma-separated |
| `ASTERIX_CATEGORIES` | Categories read from those routers, default `34,48` |
| `CAT34_RADAR_LAT`, `CAT34_RADAR_LON` | Radar position when the feed sends none (one radar only). The live CAT-034 position wins |
| `CAT34_RADAR_NAME`, `CAT34_RADAR_RANGE_M` | Marker name and maximum range |

Check port, transport and category edition in the sensor's interface document.
Without a radar position the site marker is not drawn. `python3 tools/asterix_probe.py --port <port>` shows what arrives on a UDP port.

## Database disk

Keep `EFDI_DB_DATA_DIR` on a local disk. A network or FUSE file system (for example JuiceFS) breaks database durability.
`install.sh` and `update.sh` refuse it. If `POD_STATE_DIR` is on a mounted file system, make Docker start after the mount.
