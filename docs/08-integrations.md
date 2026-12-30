# 08. Integrations

## Integrations

| Folder | Holds |
|---|---|
| `compose/bridges/` | programs that poll or connect to a product or service |
| `transformer/` | protocol decoders and encoders, one route file for each; TAK and SitaWare look layers |
| `compose/layers/` | SitaWare NFFI/FFI and TAK alert layers |

A published track appears in TAK and SitaWare automatically. Set values in the console (Integration settings) or in `compose/.env`, then select the service in `./scripts/start.sh`. The log of each service is on the Logs page. Add a new sensor with [doc 10](10-adding-a-sensor.md).

## Sensor inputs

### Connecting a sensor system (by interface)

Ask for the interface and edition the system sends, and record a sample of real output.

| Interface | Input | Settings | Note |
|---|---|---|---|
| ASTERIX over UDP or TCP | gateway listener for each category, or an edge router | `CAT<N>_PORT`, `CAT<N>_TCP=1`, `CAT<N>_BIND`, `CAT<N>_ALLOW` | give each source a unique SAC/SIC; the listener reads only loopback until `CAT<N>_ALLOW` names the senders |
| SAPIENT (BSI Flex 335) | service `sapient`: sensors dial in, or the pod dials one | `SAPIENT_LISTEN_PORT`, `SAPIENT_BIND`, `SAPIENT_ALLOW_PEER`, or `SAPIENT_HOST`, `SAPIENT_PORT` (7001) | a status report publishes the sensor's own position as a marker |
| CoT XML | service `cot-in` | `COT_UDP_PORT` or `COT_TCP_PORT`, `COT_BIND`, `COT_ALLOW`, `COT_TIMEOUT_S` | XML only, not binary TAK protocol |
| Link 16 over JREAP-C | service `stanag5516`, UDP | `STANAG5516_PORT` (3010), `STANAG5516_BIND`, `STANAG5516_ALLOW` | loopback only until `STANAG5516_ALLOW` is set; the header and J-series layouts are not verified against the standards |
| Aaronia AARTOS | an edge router on the same machine | nothing on the gateway | see AARTOS below |
| JSON, GeoJSON, MQTT | `generic_json`, `geojson`, `mqtt` | keys `raw/ingest/<source>` | see JSON below |

- A TCP listener serves up to 32 sensors at once. A UDP listener reads every allowed sender.
- An allow-list entry can carry a name: `COT_ALLOW=sensor-a=192.0.2.10,site-b=198.51.100.0/24`. For CoT the name becomes `_src` (`cot:sensor-a`) and the start of every uid. An unnamed sensor is `cot-in`.
- Send CoT sensors to `cot-in`, never to an edge router's UDP dump port. CoT on that port goes to TAK and SitaWare unchanged, with no name or release rules.
- Capture: `scripts/capture-radar-udp.sh any <file>.pcap` (UDP), `tcpdump -i any -w <file>.pcap tcp port <port>` (TCP).

### ASTERIX

Each category is one route (`cat<N>` in `transformer/protocols/vendors/asterix/cat.route.json`), run as `transformer/main.py cat<N>@zenoh|udp_listen|tcp_listen`. Categories: 1, 2, 4, 7, 8, 9, 10, 11, 15, 16, 17, 18, 19, 20, 21, 23, 25, 32, 33, 34, 48, 61, 62, 63, 65, 129, 150, 151, 152, 153, 204, 205, 237, 238, 239, 240, 244, 247, 253. ASTERIX does not define port numbers: you choose them. Confirm the producer's edition and UAP first.

| Category | Content | Edition |
|---|---|---|
| 001, 048 | monoradar plots and tracks | 1.4, 1.32 |
| 002, 034 | radar service messages | 1.2, 1.29 |
| 004 | safety net alerts | 1.13 |
| 008, 009 | weather | 1.3, 2.1 |
| 010, 011 | airport surface, A-SMGCS tracks | 1.1, 1.3 |
| 015, 016 | non-cooperative surveillance, its configuration | 1.2, 1.0 |
| 019, 020 | multilateration status, reports | 1.3, 1.11 |
| 021, 023, 033 | ADS-B reports, ground station messages, ADS-B reports of the FAA | 2.7, 1.3, 1.1 |
| 062, 063, 065 | system tracks, sensor status, service status | 1.21, 1.7, 1.6 |
| 129 | drone identification (remote ID): serial number, position, height | 1.2 |
| 204 | recognised air picture: tracks with their side | 1.0 |
| 240 | radar video (not a map feed) | 1.3 |

Other categories are decoded too: 007, 017, 018, 025, 032, 061, 150 to 153, 205, 237, 238, 239, 244 (made-up test traffic, drawn as `SIM`), 247, 253.
Categories 061, 151 to 153, 237 to 239 and 253 are messages: they go out as JSON only and no map draws them.

| Need | Set |
|---|---|
| Georeference polar or cartesian reports | `CAT1_RADAR_LAT/LON`, `CAT7_RADAR_LAT/LON`, `CAT<N>_SITE_LAT/LON` (10, 11, 15, 18, 205), `CAT48_RADAR_LAT/LON` |
| Radar details for CAT-34 | live I034/120 is preferred; else `CAT34_RADAR_LAT/LON`, `CAT34_RADAR_NAME`, `CAT34_RADAR_RANGE_M`, `CAT34_RADAR_PASSIVE=1` |
| Civil radars (drawn neutral) | `ASTERIX_CIVIL_RADARS` (`SAC-SIC` list) |
| Frames from another Zenoh router | `ASTERIX_ZENOH_UPSTREAM_ENDPOINT`, `ASTERIX_ZENOH_UPSTREAM_ROOT` (comma list; the **Edge routers** are read without it); runs `asterix_bridge.py`, which reads `<root>/raw/asterix/cat<N>` |
| Feed from an edge router | endpoint `tcp/127.0.0.1:7448`, root `<edge root>`; add an ACL rule for `<edge root>/**` |
| Decode from the raw key | `CAT<N>_ZENOH_RAW=1` |
| Categories decoded from raw keys when an upstream endpoint is set | `ASTERIX_CATEGORIES` (default `34,48`) |
| CAT-062 input | `CAT62_HOST`, `CAT62_PORT` (50062) to dial the tracker, or `CAT62_UDP=1` to listen (`CAT62_BIND`, `CAT62_ALLOW`) |

Plaintext `tcp/...:7448` is for isolated testing only. Leave `CAT34_RADAR_NAME` empty when several radars share one feed.

Tools, run by hand and not part of the pod:

```bash
python3 tools/asterix_probe.py --port 30001           # sender, port, category, SAC/SIC, rate; also --multicast-group/--multicast-interface
python3 tools/asterix_relay.py --dest 192.0.2.10:30048 # forward a radar's UDP unchanged
py .\radar_udp_relay.py --listen-port 50048            # scripts/radar_udp_relay.py on a Windows PC; set --destination-host to your edge router (port 50000)
```

### Radar site privacy

A monoradar report gives range and azimuth from the radar. With these, or the radar position, anyone can locate the radar. So the gateway hides them for every radar.

- The radar position stays in `${POD_STATE_DIR}/integrations/radar/sites.json` (mode 600). It is never published.
- Status and tracks lose site, coverage, speed and heading of the site, and `range_nm`, `range_m`, `azimuth_deg`, `rho_nm`, `theta_deg`, `x_nm`, `y_nm`, `cart_x_*`, `cart_y_*`. The raw view is not published. CAT-34 status is JSON only. TAK and SitaWare draw no radar marker or beam. Tracks still appear.
- This applies to CAT-001, 007, 010, 011, 015, 016, 018, 019, 025, 034, 048, 062 and 205.
- To show a radar (superadmin): Router settings page, "Radars shown on C2", by SAC/SIC. The file is `${POD_STATE_DIR}/integrations/radar/visibility.json`; a missing or unreadable file hides every radar. Each change is audited. Never copy this file to an edge router.
- Tracks still show the coverage area on a map. AARTOS sensor sites are published.
- JSON and MQTT records that say they are sensors (`type`, `kind`, `role`, `entity`, `device.type`; MQTT also `sensor_type`, `label`, `name`) are hidden until their source is listed on the same card ("JSON sensors", `/api/radar-sites/sources`). Targets are never hidden.

The translator code is `transformer/checks.py` (`radar_site`, `radar_privacy`, `sensor_privacy`); the gateway, edge routers and EFDI-Allies use the same code.

### AARTOS

The gateway does not connect to an AARTOS itself. Install the edge router (EFDI-Edge) on the machine where RTSA-Suite PRO runs (Windows, Linux or macOS). Its installer finds the program, translates the data there and sends finished tracks. On the gateway, approve the router on the Edge routers page or add it to **Edge routers**; nothing else is set.

### JSON, GeoJSON, MQTT, cameras

| Service | Reads | Note |
|---|---|---|
| `generic_json` | `raw/ingest/**` | flat or one-level JSON with a position; also `{"tracks":[...]}` batches. `"simulated": true` gives `SIM <id>` |
| `geojson` | `raw/ingest/**` | a GeoJSON Point Feature at any depth |
| `camera_sites` | `raw/ingest/**` | camera detections placed from a fixed site table |
| `mqtt` / `mqtt-raw` | MQTT broker | `MQTT_HOST`, `MQTT_PORT` (1883), `MQTT_TOPIC` (`sensors/#`), `MQTT_USER`, `MQTT_PASS`, `MQTT_TLS` |

`FEED_DROP_REGEX` drops test objects by uid, call sign or label. A feed translated from a common format carries `derived`; TAK and SitaWare show `DERIVED from <format>`. Uids are `INGEST-<feed>:<id>`, `MQTT-<topic>:<id>`, `HEALTH-<feed>:<id>`, `LINK16-TN-` or `LINK16-STN-`.

### Other protocols

| Service | Input | Settings |
|---|---|---|
| `nffi`, `ffi` | complete XML on `raw/nffi/{source-id}` (NFFI, FFI APP-11(D)) | `NFFI_INPUT_TOPIC` |
| `nffi-bridge`, `ffi-bridge` | dial a SitaWare NFFI/FFI server | `NFFI_HOST`, `NFFI_PORT`, `NFFI_SOURCE_ID`, `NFFI_TLS`, `NFFI_CERT`, `NFFI_KEY`, `NFFI_CA`; `FFI_*` alike |
| `cap` | CAP 1.2 XML | `CAP_INPUT_TOPIC`, `CAP_ACTIVE_ONLY`. A Cancel removes the alert. A Test or Exercise is never active |
| `sensor-health`, `mission-route` | Zenoh | `SENSOR_HEALTH_INPUT_TOPIC`, `MISSION_ROUTE_INPUT_TOPIC`. Health is published without position unless the sensor is listed |
| `stanag4586` | TCP to a VSM | `STANAG4586_HOST`, `STANAG4586_PORT`, `STANAG4586_PROFILE=legacy_ed3_approx` (compare with your ICD first), or `STANAG4586_ZENOH_RAW=1` |
| `stanag4607` | `raw/stanag_4607/**` (GMTI) | |
| `stanag4609` | KLV (MISB ST 0601) | `STANAG4609_SRT_URL`, `STANAG4609_SOURCE`, `STANAG4609_VIDEO_RELAY_ENABLE`, `STANAG4609_VIDEO_PATH` |
| `*-raw` | raw socket to Zenoh | `SAPIENT_RAW_PORT`, `STANAG4586_RAW_PORT`. These listen on all addresses with no sender check: firewall them |

Do not run a `-raw` service and its decoder on the same UDP port.

### Open-data bridges

| Service | Source | Settings |
|---|---|---|
| `meteolt` | meteo.lt weather | |
| `dronuradaras` | dronuradaras.lt acoustic network; a marker goes after 3 minutes offline | |
| `dangausakis` | air-raid alerts, zones, ADS-B, NEPTUN threats, country borders | `DANGAUSAKIS_*` (`POLL_S`, `COUNTRIES`, `ZONES`, `COUNTRY_ZONES`, `COMMUNITY`, `EVENTS`, `DIRECT_SOURCES`, `BORDERS`, `REGION_SPLIT`, `COAST`), `NEPTUN_*` |
| `deepstate` | DeepStateMap frontline | `DEEPSTATE_*` |
| `mapa` | MAPA.UA air threats | `MAPA_*` |
| `geoconfirmed` | GeoConfirmed events | `GC_*` |
| `dronestrikemap` | Drone Strike Map | `DSM_*` |

Every setting and default is in `compose/.env.example`. A failed read never removes markers. Follow the terms of each source (credit, poll rate). NEPTUN needs a visible link to `https://neptun.in.ua/` and polls no faster than every 5 s. Borders come from OpenStreetMap (ODbL). `dangausakis` and `dronuradaras` also publish the fetched response under `<root>/raw/<source>/<feed>`.

### Video

`mediamtx` receives RTMP (1935) and serves RTSP (8554) and WebRTC. Install it with `scripts/install-mediamtx.sh`. It needs `MEDIAMTX_API_PASS` and `MEDIAMTX_PUBLISH_PASS`, and no `runOn*` line in `mediamtx.yml`. Publishing from another host needs `?user=efdi-pub&pass=<password>`.

| Service | Does |
|---|---|
| `video-autodetect` | finds H.264, H.265, MJPEG and drone video (MPEG-TS, STANAG 4609) on any local key and sends it to mediamtx (`VIDEO_AUTODETECT_MAX`, `_MAX_CONVERT`) |
| `video-zenoh-bridge` | Zenoh-native video prototype; needs `gst-plugin-zenoh` |
| `video-klv` | shows KLV values on video tiles (`VIDEO_KLV_MAX`) |

## C2 outputs and inputs

Setup: [doc 06](06-atak-and-sitaware-setup.md) and [doc 09](09-c2-zenoh-runbook.md). Output and input are separate services.

| Service | Direction |
|---|---|
| `tak_layer` | tracks to TAK (CoT over TCP/mTLS) |
| `tak-bridge` | TAK CoT to Zenoh |
| `tak_alert_layer` | alerts to TAK GeoChat (opt-in; chat for `TAK_ALERT_CHAT_COUNTRIES`, default `LT,LV,EE,PL`) |
| `sitaware_layer` | tracks to SitaWare (NVG feed, SitaWare polls) |
| `sitaware-nvg-bridge` | SitaWare NVG export URLs to Zenoh |
| `nffi_layer`, `ffi_layer` | TAK users to SitaWare force tracking |

Main settings are `TAK_HOST`, `TAK_PORT`, `TAK_TLS`, `TAK_CERT`, `TAK_KEY`, `TAK_CA`, `TAK_TLS_SERVER_NAME`, `TAK_HOST_FALLBACK`, `TAK_INGEST_*`, `SITAWARE_HQ_NVG_*`, `NFFI_LAYER_*`, `FFI_LAYER_*`. A TAK user reaches SitaWare only through NFFI or FFI.

- A CoT event with an apostrophe in its uid crashes WinTAK: the layer percent-encodes unsafe characters.
- TAK "suspect" is drawn hostile; joker and faker are hostile with `EXERCISE`. Names of simulated targets start with `SIM`, exercise tracks with `EXERCISE`.
- The radar beam and keepalive: `TAK_RADAR_BEAM_HZ` (5), `TAK_RADAR_KEEPALIVE_S` (60). A silent radar stays `RADAR_SILENT_HOLD_S` (600).
- SitaWare gets a radar beam as drawn at the moment it fetches the feed.
- What does not move goes to TAK once, and again when something a user sees changes, after a reconnect, and as a keep-alive every `TAK_KEEPALIVE_S` (60, `0` = send every report). This applies to ground sensors, radar sites and drawn shapes (from their second unchanged report) and to any track with no speed (from its third). Such an object lives three keep-alive periods on the clients. When its source is silent for its own stale time, the layer deletes it. A TAK client that connects later gets it at the next keep-alive. If `tak_layer` stops, the object can stay up to that lifetime (180 s).
- SitaWare force tracking (`nffi_layer`, `ffi_layer`) does the same for a TAK user that stands still: sent when something other than the time changes, to a new connection at once, and otherwise every `NFFI_LAYER_KEEPALIVE_S` (`FFI_LAYER_KEEPALIVE_S`; 60, `0` = every report). The position time SitaWare shows for such a user can then be up to that old: keep the value below the time SitaWare drops a silent track. The NVG feed is pulled by SitaWare and always holds every object.

### Several TAK servers

Add TAK servers as rows in Runtime Control, Integration settings (name, address, fallback, port, TLS, `alerts`, `receive`, own certificate or the gateway's). Each row is its own process (`ep-tak-<name>-<role>`); the control agent restarts stopped ones. The server in `.env` keeps running: do not add it as a row too.

With `receive` on, users of one TAK server go to the other TAK servers, never back to their own. A release rule for source `tak` that lists only `sitaware` keeps users on their own server. SitaWare imports are not fed to any SitaWare output.

### Edge CoT and NVG

An edge router labels CoT and NVG on its UDP port as `raw/cot` and `raw/nvg`. Set `EDGE_RAW_ROOTS` (comma list of edge namespaces) and `EDGE_RAW_RATE_PER_S` (200).

- CoT goes to TAK byte for byte after checks (64 kB, no DTD, valid uid, type, times, position; stale within 7 days). A failing event is dropped and counted.
- SitaWare gets the NVG items in the merged feed, which is rebuilt. Each edge's latest document is also served unchanged at `<feed path>/edge/<name>`.
- An edge router with `EDGE_TRANSLATE=1` also sends its CoT targets as tracks. In TAK, a target that already went raw is not drawn again from its track. SitaWare gets the track only.

### Release rules

A release rule limits where one source goes. Without a rule, it goes to every C2.

- Router settings page card "Onward release (C2)", or `GET/PUT /api/release-rules` (superadmin, audited). File: `${POD_STATE_DIR}/integrations/release/rules.json`.
- `source` is the start of the track's `_src` (`ingest:` covers every ingest feed). The longest match wins. An optional `affiliation` rule is tried first. `to` lists `tak`, `sitaware` or partner targets `out-<name>`; an empty list holds the source back.
- A rule only stops drawing. The data stays in Zenoh.

## Publishing on Zenoh

### Egress topic views: `/sapient`, `/json`, `/proto`, `/raw`

Each point track is on one object key with these views. See [doc 13](13-topic-taxonomy.md).

| View | Key | Payload |
|---|---|---|
| JSON | `…/{id}/tracks/v1` | flat JSON; TAK and SitaWare draw from it |
| SAPIENT | `…/{id}/sapient/tracks/v1` | BSI Flex 335 v2 `SapientMessage`: the exchange contract with other systems |
| Protobuf | `…/{id}/proto/tracks/v1` | protocol-specific message |
| ASTERIX | `…/{id}/asterix/tracks/v1` | air tracks, CAT 062 |
| Raw | `…/{id}/raw/tracks/v1` | original bytes in a `RawEnvelope` |

Areas and lines are JSON only. `/raw` is the only view that never loses a field; a field a view cannot carry is dropped and logged (`[translate] ... does not carry`).

The SAPIENT view keeps `uid`, source and affiliation in `efdi_*` object_info. The decoder restores them only from trusted nodes (`SAPIENT_NODE_ID`, `SAPIENT_TRUSTED_NODES`). A node id is a label, not a credential: the Zenoh ACL decides who may publish.

A radar track number is reused. After 60 s without a report, or an impossible jump, the number becomes a new target (`track_generation`, uid `<sac>-<sic>-<number>-g<n>`).

High-rate feeds with exact-key registries use one collection key with the id in the payload (`publish_collection()`).

The SAPIENT `.proto` files in `transformer/protocols/vendors/sapient/sapient_msg/` are copied unchanged from [dstl/SAPIENT-Proto-Files](https://github.com/dstl/SAPIENT-Proto-Files) (Apache 2.0; BSI owns the standard). Do not edit them.

### Encoders

Protocol modules decode and encode in the same file. Polar ASTERIX categories (1, 7, 34, 48) write only polar values: never use them for C2 output. Items with a radar's own position are never written. The ASTERIX encoders are not wired to outputs except the CAT 062 view.

## Multi-source and multi-gateway

### Fusion: what becomes one marker

Two markers for one object are accepted; one marker for two objects is not.

| Case | One marker? |
|---|---|
| Radar and ADS-B | only by identity: same ICAO address, or same squawk at the same height within 2 NM, one candidate. Shared squawks (7000, 2000, `xx00`) never count |
| Two ASTERIX radars (different SAC/SIC) | by position and motion; never a target with a transponder and one without |
| A device says so | a SAPIENT fusion node's track replaces its listed detections; a peer copy with our track's ICAO address gives way |
| Same address or distinctive name under another id | the poorer copy is held back |
| TAK, SitaWare, NEPTUN, peers | never by position |

Different height, speed, heading, name, side or class keeps two tracks apart. The kept marker says `ALSO REPORTED BY`. Every copy stays on Zenoh. Each route states a `kind` (`radar`, `mlat`, `adsb`, `system`, `detection`, `telemetry`); a track without one is never joined. The rules are in `transformer/fusion/track_merge.py`, run by `track-fusion` (`direct.py --merge` standalone). `FUSION_CROSS_SOURCE=0` turns it off. Settings: [doc 07](07-service-reference.md).

### Partners and peers (relay-bridge)

A router does not re-key data. `relay-bridge` copies what arrives under other keys to the peer's own root `<prefix>/peer-<name>`.

| Setting | Meaning |
|---|---|
| `RELAY_KEYS` | empty (default) = every key not ours is a peer named by its first segment (under `from/`, `<country>-<org>`). `<prefix>/forces/<name>/**` and `<prefix>/routerin<N>/<name>/**` (one of our other forces, behind a RouterIN) is the peer `<name>`. `name=key` entries narrow it |
| `RELAY_SKIP` | more roots to ignore |
| `RELAY_ALIASES` | `<segment>=<name>,...` readable names |
| `RELAY_MAX_PEERS` | 64 |

| Peer data | Goes to |
|---|---|
| ASTERIX frames | `raw/asterix/cat<N>`, with a decoder process per category and its own state |
| NFFI, FFI, CAP, SAPIENT, STANAG | that protocol's route (each module has `sniff()`) |
| a finished track in our own key layout (`<root>/<domain>/<source>/…/<affiliation>/…/tracks/v1`, any sender that runs the transformer) | the same key below the peer's root, unchanged. Its SAPIENT and ASTERIX views are read only when the peer sends no JSON |
| other JSON, JSON CoT (`tak_cot`) | `raw/ingest/<key>`, `raw/cot-json/<key>` |
| CoT, NVG | `raw/cot`, `raw/nvg`, and decoded to tagged tracks |
| anything else | `raw/other/<key>`, counted as undecoded |

Peer tracks are tagged `_src: peer-<name>:…`, uid `peer-<name>-…`; `translated-ingest` adopts only the JSON view. A peer's raw CoT or NVG never goes to TAK or SitaWare. Our own root, admin keys, `raw`, `ctl`, `_meta`, `_history`, `_backfill`, edge roots and payloads over 1 MB are not relayed. Check: `GET /api/peers` or the Live traffic page ("Peer feeds").

Strict access control for a direct foreign router is the Partners field on the Router settings page ([doc 12](12-zenoh-admin-gui.md)).

**Sharing our tracks.** `${POD_STATE_DIR}/integrations/release/out-targets.json`: `{"targets": [{"name", "key", "format": "tak_cot", "ping", "site", "min_s"}]}`. Each target has its own session, key and release name `out-<name>`. Release rules and twin hold-back apply. A peer's own tracks are never sent back. Give every gateway the same targets: each sends the tracks under its own root. Set the Router settings field "Shared keys (to a partner)" for the keys.

### Edge-translated tracks

An edge router can translate its own data and publish finished tracks under its root. `translated-ingest` adopts the tracks of every router on the Router settings page list **Edge routers**, unchanged, without `raw`, `ctl`, `_meta`, `_history`, `_backfill` or radar site fields. A change of the list works at once, without a restart. `TRANSLATED_ROOTS` names more roots that are not on the list.

An edge that translates ASTERIX itself (`EDGE_TRANSLATE=1` there) also goes into `EDGE_TRANSLATES_ROOTS`. `asterix-bridge` then skips its raw frames; otherwise its radar tracks appear twice. Do not list an edge that only translates AARTOS: its radar data would be lost.

### Edge commands and buffered data

`POST /api/edge-control/send` (superadmin) sends a signed command; see [doc 12](12-zenoh-admin-gui.md).

- An edge buffers samples (`EDGE_BUFFER_SAMPLES`) during a link cut. The gateway recovers `…/raw/…` topics unless `EFDI_RECOVER_RAW=0` (`EFDI_RECOVER_RAW_MAX_AGE_S`, 120). Lost samples: `GET /api/data-stats` (`missed`), `/api/metrics` (`efdi_samples_missed_total`).
- What the buffer cannot hold is lost: neither the edge nor the gateway keeps data on disk.

### Several gateways feeding one C2

Only one gateway sends to each C2 instance. The others stand by and take over. The lowest live lease token `<prefix>/_lease/c2-feeder/<target>/<priority>-<name>` feeds (`C2_FEED_PRIORITY`, default 100, lower wins). Over TLS the TAK lease is keyed on the server's certificate. Over plain TCP set the same `TAK_FEED_ID` (`SITAWARE_FEED_ID`, `NFFI_FEED_ID`, `FFI_FEED_ID`) on each gateway. It fails open: gateways that cannot see each other both feed. SitaWare's IP1 Client takes one connection, so only the feeding gateway connects to it. Give SitaWare one NVG subscription per gateway, or one address through HAProxy ([06](06-atak-and-sitaware-setup.md), several gateways). The same leases (`translate`, `C2_FEED_SETTLE_S`) let only one gateway re-key each peer or edge source. A restarted gateway keeps all its tokens back until `C2_FEED_WARM_S` (3900 s) has passed or no other gateway holds the lease. So the feeds and the sources move together: a feed holds only what its own gateway re-keys.

## Before you connect a feed

Get: protocol, category, edition and framing; address, port and who dials; authentication; sample messages with create, update and delete; coordinate and altitude reference, units; time base, rate, stable ids, delete rules; affiliation and confidence meaning; maximum size and rate. If the edition, framing or coordinate reference is unknown, do not guess.
