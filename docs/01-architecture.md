# 01 — Architecture

## Data flow

```mermaid
flowchart LR
  S[Sensors, feeds, edge routers] --> B[Bridges and decoders]
  C[TAK Server, SitaWare] --> I[C2 inputs]
  B --> Z((Zenoh router))
  I --> Z
  Z --> L[Layers]
  L --> C
  Z <-->|mTLS| U[Other Zenoh routers]
```

1. A source sends data. A bridge or an edge router publishes it on Zenoh.
2. A decoder turns it into a track: position, time, identity, affiliation and source.
3. The decoder publishes the track under a key that describes it ([13](13-topic-taxonomy.md)).
4. A layer draws the track and its bridge sends it to TAK Server or SitaWare.
5. C2 inputs bring TAK and SitaWare tracks back to Zenoh. Loop guards stop echoes.

## Naming

| Name | Meaning |
|---|---|
| bridge | A process that connects to something: a sensor, a feed, a C2 system |
| layer | The code that makes tracks into C2 objects |
| protocol | Pure decode and encode code with no network input or output |
| route | A `.route.json` file beside a protocol: its input and output |

## What runs where

| Where | What |
|---|---|
| Containers (`compose/docker-compose.yml`) | `zenoh-router`, `zenoh-admin`, `zenoh-admin-db` (PostgreSQL), `zenoh-admin-proxy` (Caddy) |
| Host processes | Every bridge, decoder and layer, started by `scripts/start.sh` |

- Each host process has a PID file in `${POD_STATE_DIR}/.pids/` and a log in `${POD_STATE_DIR}/logs/`.
- `supervisor` restarts a process that crashed. A stopped service stays stopped.
- Host processes connect to `ZENOH_LOCAL_ENDPOINT`, plain TCP on loopback. Never open this port to a network.
- The console has no Docker access. It asks the `admin-control` host process.
- `scripts/confine.sh` starts services without Docker, `sudo` or secrets ([05](05-launching-and-operations.md)).

## Router

| Subject | Fact |
|---|---|
| Image | `efdi-zenoh-router:1.10.2-pq-crl-acl-3`: zenohd 1.10.2 with patches from `compose/zenoh-router/patches/` |
| Key exchange | Offers hybrid post-quantum groups (X25519MLKEM768) first, falls back to X25519. Certificates are ECDSA X.509 |
| Revocation | With `EFDI_CRL_MIRRORS` set, the router refuses revoked certificates ([03](03-bootstrap-and-install.md)) |
| Access rules | A certificate name decides what a router can read and write. The Router settings page makes the rules ([12](12-zenoh-admin-gui.md)) |
| Deny rules | A write that touches a denied key is refused, also a wildcard write |
| Client library | Python `eclipse-zenoh==1.9.0`. Keep this version |

The router dials the upstream routers (`ZENOH_FABRIC_ENDPOINTS`) over mTLS. Edge routers dial the gateway.

## Track views

One point track has three views. Areas and lines have only JSON.

| View | Key tail | Format |
|---|---|---|
| JSON (working view) | `…/{id}/tracks/v1` | JSON |
| SAPIENT | `…/{id}/sapient/tracks/v1` | BSI Flex 335 v2 protobuf |
| Protobuf | `…/{id}/proto/tracks/v1` | protobuf, message name in the Zenoh encoding |

Air tracks can also have an ASTERIX CAT-062 view. A raw view exists where the original bytes are kept.
Key names are built in `transformer/protocols/vendors/random/track_views.py`.

## Transformer

`transformer/` holds the engine (`engine.py`, `main.py`), the protocols, the routes and the TAK and SitaWare drawing code.
EFDI-Edge and EFDI-Allies use the same files. `tools/check-shared.sh` finds differences. `tools/sync-shared.sh --apply` copies them.
Gateway-only checks (duplicates, echoes, release rules) are in `compose/protocols/`.

## Code examples

`examples/` has small producer and consumer programs. They show delivery checks, self-describing encoding, a subscriber that catches up after a cut,
a publisher with a cache and liveliness presence. Set the router endpoint and certificates as each file header says.
