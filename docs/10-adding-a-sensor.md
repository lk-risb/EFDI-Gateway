# 10. Add a sensor or protocol

First check [Connecting a sensor system](08-integrations.md#connecting-a-sensor-system-by-interface): ASTERIX, SAPIENT, CoT, Link 16 over JREAP-C and JSON sensors need settings only.

## 1. Choose the kind

| Kind | Use when | Where |
|---|---|---|
| Protocol | you decode a wire format | `transformer/protocols/vendors/<vendor>/<name>.py` plus `<name>.route.json` |
| Bridge | you connect to a product or service (poll an API, open a vendor socket) | `compose/bridges/vendors/<vendor>/<name>_bridge.py` |

A protocol module is pure: `decode(data, origin)` returns `[(record, hints)]`, and `encode` is in the same file. No Zenoh, sockets, keys or environment. The route file names the input (a key, `tcp_listen`, `tcp_connect`, `udp_listen`) and the outputs. Run it with `python3 transformer/main.py <route>`.

A polling bridge uses `PollBridge` in `compose/protocols/vendors/random/poll_runner.py`: you supply `fetch()` (`None` means unreadable and retracts nothing), `put` and `retract`.

## 2. Record and schema

A moving object needs `_ts`, `_src`, `uid`, `lat_deg`, `lon_deg`, and optionally `speed_ms`, `heading_deg`, `geo_alt_m`, `callsign`. It fits `NormalizedTrack` (`transformer/protocols/vendors/random/proto/normalized_track.proto`).

Write a new `.proto` only for structure that does not fit (for example an area), under `transformer/protocols/vendors/random/proto/`. Then run `scripts/generate-protobuf.sh`. Generated files are not committed.

## 3. Publish

Publish points with `publish_dual(session, topic, record, message_class)` from `protocols.vendors.random.gateway`. It writes the JSON, SAPIENT and protobuf views ([doc 13](13-topic-taxonomy.md)). Give the topic up to `entity`: `{domain}/{source}/{modality}/{affiliation}/{entity}`. TAK and SitaWare outputs subscribe by themselves.

Every host, port, URL and credential comes from an environment variable. Add each one to `compose/.env.example`.

## 4. Register the service

| File | Add |
|---|---|
| `compose/services.list` | one line: name, group, script, direction, flags, description |
| `scripts/start.sh` | a case in `launch()` (`_start <name> ../transformer/main.py <route>` for a protocol) and in `svc_ready()` |

## 5. Test

Add golden vectors: `transformer/tests/vectors/<route>/<case>.json` with `input` (or `input_hex`), `origin` and `expect` (the records; `[]` means not a track). Optional: `env` and `before_hex`. `transformer/tests/test_protocol_vectors.py` requires a vector for every route. `transformer/tests/vectors/SOURCES.md` marks vectors from a public specification and vectors from current output.

| Tool | Shows |
|---|---|
| `transformer/tools/loss-matrix.py [--detail]` | how many decoded keys reach each output |
| `transformer/tools/field-report.py` | record keys each protocol produces, and which the SAPIENT view drops |
| `transformer/tools/asterix-cross-check.py` | ASTERIX values compared with the `asterix_decoder` package |
| `transformer/tools/asterix-spec-vectors.py --specs <dir> --write` | vectors from ASTERIX specification files |

A route with a non-public format sets `"distribution": "controlled"`. A build with `EFDI_MAX_DISTRIBUTION=public` does not load it.

`transformer/` is a git submodule: the [transformer](https://github.com/lk-risb/transformer) repository, which EFDI-Edge and EFDI-Allies use too. Change a protocol there, release it there, and `tools/release.sh` takes the new version along. To try a change here first, edit it in `transformer/` and commit it from that folder.

Other shared files must be identical in EFDI-Edge and EFDI-Allies (`tools/check-shared.sh`, `tools/sync-shared.sh --apply`).

```bash
./scripts/start.sh --service <name>
```

Then check the key on the Live traffic page and the object on the TAK or SitaWare map.

## 6. Map symbol and docs

If no rule matches your affiliation and entity, add a CoT type to `_TOPIC_COT` in `transformer/layers/vendors/tak/tak_layer.py` and a symbol to `_TOPIC_SIDC` in `transformer/layers/vendors/sitaware/sitaware_layer.py`. A track with no rule is dropped by that output.

Add the settings to [doc 08](08-integrations.md).
