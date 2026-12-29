# 07 — Service reference

`scripts/start.sh` starts these services. `./scripts/start.sh --check-all` shows what each one needs.

## Infrastructure

| Service | Function |
|---|---|
| `zenoh` | Zenoh router container |
| `admin-control` | Host agent for the console |
| `cert-renewer`, `swarm-cert-renewer` | Renew the gateway and uplink certificates |
| `supervisor` | Restarts crashed services |
| `presence` | Liveliness token per live service (`{root}/_meta/alive/<service>`) |
| `router-watchdog` | Restarts a router that accepts no clients (`ROUTER_WATCHDOG=0` turns it off) |
| `ntfy-alerts` | Alerts to your ntfy server (`NTFY_URL`) |

## Open data sources

| Service | Source and result |
|---|---|
| `meteolt` | meteo.lt weather stations |
| `dangausakis` | dangausakis.lt region alerts and zones, ADS-B aircraft, NEPTUN drone and missile threats, land borders and coasts from OpenStreetMap and geoBoundaries |
| `deepstate` | deepstatemap.live unit and attack markers, hourly |
| `mapa` | mapa.ua air threat reports, with trail lines |
| `dronestrikemap` | dronestrikemap.com strike places and air-raid regions |
| `geoconfirmed` | geoconfirmed.org conflict events of the last days |
| `dronuradaras` | dronuradaras.lt acoustic sensors and detections |

Settings: `DANGAUSAKIS_BORDERS`, `DANGAUSAKIS_COAST`, `DANGAUSAKIS_REGION_SPLIT`, `DANGAUSAKIS_BORDER_REFRESH_S`, `DEEPSTATE_POLL_S`, `DEEPSTATE_MARKERS`; more in `compose/.env.example`.
These are volunteer or public sources, not radar. Follow their licences and credit them.

## Sensor inputs

| Service | Function |
|---|---|
| `asterix` | One decoder per ASTERIX category (`CAT<N>_PORT`, or raw frames from another router) |
| `sapient-raw`, `sapient` | SAPIENT (BSI Flex 335) socket and decoder |
| `stanag4586-raw`, `stanag4586` | STANAG 4586 UAV data. `STANAG4586_HOST`, `STANAG4586_PORT`. Off until `STANAG4586_PROFILE=legacy_ed3_approx`; check that layout against your interface document |
| `stanag4609-raw`, `stanag4609` | SRT video with KLV metadata to tracks |
| `stanag5516-raw`, `stanag5516` | Link 16 over JREAP-C; senders in `STANAG5516_ALLOW` |
| `cot-in` | CoT XML from sensors: `COT_UDP_PORT`, `COT_TCP_PORT`, senders in `COT_ALLOW` |
| `mqtt-raw`, `mqtt` | MQTT broker to Zenoh, then JSON to tracks |
| `nffi`, `ffi` | NFFI and FFI XML to friendly force tracks |
| `cap` | CAP 1.2 alerts |
| `sensor-health`, `mission-route` | Sensor status; UAV routes and corridors |
| `generic_json`, `geojson`, `camera_sites` | JSON with a position, GeoJSON points, camera detections |

`*-raw` services publish bytes under `…/raw/…`. The decoder reads them from Zenoh. Connection details: [08](08-integrations.md).

## C2

| Service | Function |
|---|---|
| `tak_layer` | Tracks to TAK Server. Raw CoT and NVG of the edges in `EDGE_RAW_ROOTS` pass on (empty = none), limit `EDGE_RAW_RATE_PER_S` per edge |
| `tak-bridge` | TAK Server to tracks |
| `tak_alert_layer` | Acoustic detections and air alerts as TAK GeoChat (`TAK_ALERT_CHAT_COUNTRIES`) |
| `sitaware_layer` | NVG feed that SitaWare reads |
| `sitaware-nvg-bridge` | Reads SitaWare NVG exports |
| `nffi_layer`, `ffi_layer` | TAK users as force tracks to SitaWare |
| `nffi-bridge`, `ffi-bridge` | Force tracks from a C2 system |

## Tracks, relay and video

| Service | Function |
|---|---|
| `track-fusion` | Joins copies of one object, names radar tracks from ADS-B |
| `relay-bridge` | Puts other organisations' data under `peer-<name>` roots and sends your tracks to them |
| `translated-ingest` | Takes tracks that an edge router already decoded (Router settings page, **Edge routers**) |
| `mediamtx` | Video: RTMP in, RTSP and browser out |
| `video-autodetect` | Finds H.264, H.265 or MJPEG on any key and shows it on the video wall |
| `video-zenoh-bridge` | Video from one Zenoh key to mediamtx |
| `video-klv` | Shows KLV values on the video tile |

## Fusion settings

Joining by position is between ASTERIX radars only. Transponder names need the same ICAO address or a unique squawk. Two markers for one object are preferred to a wrong join.

| Setting | Default | Meaning |
|---|---|---|
| `FUSION_CROSS_SOURCE` | `1` | `0` turns joining by position off |
| `FUSION_CE_SOURCES` | | Position error per source in metres: `radar-x=150,radar-y=60` |
| `FUSION_CE_AIR_M`, `FUSION_CE_SURFACE_M` | `50`, `10` | Error for other sources |
| `FUSION_MERGE_AIR_M`, `FUSION_MERGE_SURFACE_M` | `1500`, `150` | Further apart is never one object |
| `FUSION_MERGE_ALT_M` | `300` | Same for height |
| `FUSION_MERGE_CONFIRM_S`, `FUSION_MERGE_CONFIRM_N` | `5`, `2` | Time and reports before a join |
| `FUSION_MERGE_AMBIGUITY` | `2.0` | Higher joins less |
| `FUSION_MERGE_MAX_AGE_S`, `FUSION_MAX_AGE_S` | `30`, `60` | Forget a copy; maximum age of an ADS-B name |
| `FUSION_NEPTUN_MIN_NM`, `FUSION_NEPTUN_MAX_NM` | `1.0`, `5.0` | Distance for the NEPTUN remark |
| `FUSION_STRIKE_M` | `100` | Joins strike markers of two sources |

## Video

| Direction | Protocol | Port |
|---|---|---|
| In | RTMP | 1935 |
| Out | RTSP (TCP) | 8554 |
| Out | WebRTC through the console | 8189/udp |

- Publishing needs a password: `rtmp://<gateway>:1935/<path>?user=efdi-pub&pass=<MEDIAMTX_PUBLISH_PASS>`. Reading is open.
- Recording: 1-minute segments, 10 minutes kept.
- `STANAG4609_VIDEO_RELAY_ENABLE=1` also sends STANAG 4609 video to mediamtx (`STANAG4609_VIDEO_PATH`).
- `video-autodetect` needs `ffmpeg`. It converts H.265 and MJPEG to H.264. Limits: `VIDEO_AUTODETECT_MAX`, `VIDEO_AUTODETECT_MAX_CONVERT`, `VIDEO_AUTODETECT_IDLE_S`.
