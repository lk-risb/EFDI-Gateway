# 06 — TAK and SitaWare

## TAK Server

ATAK and WinTAK get tracks only through a TAK Server.

1. In the TAK repository run `make add-service NAME=<name>`. It writes `certs/<name>/{ca,cert,key}.pem`.
2. Upload them in Integration Settings, **TAK and CoT**: the three files, or one zip of the folder. A single file wins over the zip.
3. Set `TAK_HOST`, `TAK_PORT=8089` and `TAK_TLS=1`.
4. Start `tak_layer` (to TAK) and, if needed, `tak-bridge` (from TAK).

Use the TLS input. Events sent to the anonymous input 8087 do not reach clients on 8089.
Other settings: `TAK_CA`, `TAK_CERT`, `TAK_KEY`, `TAK_TLS_SERVER_NAME`, `TAK_DRAWING_STATE`.
More TAK servers: add rows on the Runtime Control page. Upload error `Permission denied`: see [11](11-troubleshooting.md).

## SitaWare: NVG feed to SitaWare

`sitaware_layer` serves the current tracks as one NVG 2.0.2 document. SitaWare reads it. SitaWare 6.22 and newer use `https://<host>/sw`.

```bash
SITAWARE_HQ_NVG_ENABLE=1
SITAWARE_HQ_NVG_BIND=0.0.0.0            # an IP address only, never a URL
SITAWARE_HQ_NVG_PORT=8088
SITAWARE_HQ_NVG_PATH=/nvg
SITAWARE_HQ_NVG_USER=<feed-user>
SITAWARE_HQ_NVG_PASS=<random-password>
SITAWARE_HQ_NVG_TLS_CERT=/path/to/server-cert.pem
SITAWARE_HQ_NVG_TLS_KEY=/path/to/server-key.pem
SITAWARE_HQ_NVG_STALE_S=120             # at least 2 times the slowest source interval
SITAWARE_HQ_NVG_MAX_TRACKS=10000
```

The console card **SitaWare HQ** writes the same values. Grey text in a field is an example, not a saved value.
`SITAWARE_HQ_NVG_ALLOW_ANONYMOUS=1` and `SITAWARE_HQ_NVG_ALLOW_INSECURE_HTTP=1` are for an isolated test network only.

In SitaWare:

1. Create an NVG layer with **Persist tracks** off (for example `/efdi-live`).
2. In **SitaWare Communication, NVG, NVG Import Subscriptions** add a subscription: `https://<gateway>:8088/nvg`, the feed user, interval 10 s.
3. Install the CA of the feed certificate on the SitaWare host.

Test from the SitaWare host:

```powershell
curl.exe -u "<feed-user>:<password>" -sS -o NUL -w "%{http_code}`n" https://<gateway>:8088/nvg
```

| Symptom | Fix |
|---|---|
| Points do not react to clicks | Clear **Read Only** on the layer |
| Tracks flicker | Raise `SITAWARE_HQ_NVG_STALE_S` and the layer expiration period |
| Old objects stay | NVG has no delete. Point the subscription to a new layer, check it, delete the old one. Never clear a shared layer |
| `rejected unauthorized request` in the log | Set the feed user and password in the subscription |

## SitaWare: one address for several gateways

SitaWare polls one address. HAProxy sends each poll to the gateway that feeds now, so the picture stays when a gateway is lost.

```haproxy
frontend sitaware_feed
    mode http
    bind :8088
    acl internal src 10.0.0.0/16 100.64.0.0/10 127.0.0.0/8
    http-request deny if !internal
    default_backend sitaware_feed

backend sitaware_feed
    mode http
    option httpchk HEAD /feeding
    http-request set-header X-Feed-Failover 1
    retries 3
    option redispatch 1
    retry-on conn-failure empty-response response-timeout 503
    timeout server 5s
    default-server check inter 1s fall 2 rise 1 observe layer7 error-limit 1 on-error mark-down
    server gateway_1 <GATEWAY_1>:8088
    server gateway_2 <GATEWAY_2>:8088 backup
```

- `/feeding` needs no login. It answers 200 on the gateway that feeds and 503 on one that stands by.
- Without HAProxy, a gateway that stands by answers an **empty** document, and SitaWare clears its map. Never put several gateways behind one DNS name only.
- With the `X-Feed-Failover` header it answers 503 instead, so an empty document never passes through HAProxy.
- A gateway that starts again waits 65 minutes (`C2_FEED_WARM_S`) before it takes the feeds and the edge routers back: the slowest source sends once an hour. The other gateway feeds meanwhile. If no other gateway does, it feeds at once, and slow objects come back when their source sends again.
- Every gateway needs the same feed user, password, path and port, and must be on the member list (Gateway Sync, or `EFDI_LEASE_MEMBERS`).
- Feed over HTTPS: add `ssl crt <file>` to `bind`, and `ssl verify required ca-file <CA file>` to each `server`.

## SitaWare: NVG import from SitaWare

`sitaware-nvg-bridge` reads NVG 2.0 export URLs (`…/track-server/rest/v1/nvg/export2.0/<id>`).
Add them in the console: **Config, Integration Settings, SitaWare HQ, NVG import**.

| Field | Meaning |
|---|---|
| Name | Part of the key and of the marker id |
| Export address | **A password.** Kept in a mode-0600 file, never shown or logged. If it leaks, make a new export |
| Also areas and lines | Import polygons and lines too (off by default) |
| Verify certificate, CA file | Use a CA file instead of turning verification off |

- Only HTTPS. `SITAWARE_NVG_ALLOW_INSECURE_HTTP=1` allows HTTP on a test network.
- Poll every `SITAWARE_NVG_POLL_S` (10) seconds, resend every `SITAWARE_NVG_REPUBLISH_S` (60).
- Export the layer with the other users' data, not the layer that this gateway feeds, and not an aggregated layer.
- SitaWare drawings arrive in TAK with their colours. Objects that this gateway sent are skipped.

## Drawings TAK to SitaWare

`tak-bridge` reads TAK drawing shapes and SitaWare shows them with the user's colours. A TAK delete removes them.
TAK devices and markers get keys by type (`eud`, `hq`, `vehicle`, `sensor`, `equipment`, `installation`, `unit`). Set the HQ role on a TAK device at HQ.

## Force tracks (NFFI and FFI)

SitaWare has no REST call for unit positions. Force tracks go by NFFI (STANAG 5527) or FFI (APP-11 D). TAK users reach SitaWare only this way.

| Direction | SitaWare side (NFFI and FFI Manager) | Gateway side |
|---|---|---|
| TAK users to SitaWare | **IP1 Client** with a destination layer and port | `FFI_LAYER_CONNECT=host:port`, start `ffi_layer` (or `NFFI_LAYER_CONNECT`, `nffi_layer`). Run only one |
| SitaWare to TAK | **IP1 Classic Server** with source layer, port and a **contract** for this gateway | `FFI_HOST`, `FFI_PORT`, start `ffi-bridge` (or `NFFI_*`, `nffi-bridge`) |

- `NFFI_LAYER_VERSION` (1.3), `FFI_LAYER_SYMBOL_STANDARD` (`APP-6(B)`), `NFFI_LAYER_HEADER_SYSTEM`, `_SUBSYSTEM`, `_COUNTRY`.
- Position 0,0 and hand-placed points are not sent. A TAK emergency sets the alert flag.
- `NFFI_LAYER_FRAMING` (`ip1`), `NFFI_LAYER_C2` (console card), `NFFI_SOURCE_ID`, `FFI_SOURCE_ID`, `NFFI_INPUT_TOPIC` (default `…/raw/nffi/*`).
- `SITAWARE_URL` only names SitaWare on the topology map.
- Set **System** and **Sub System** of the server to your own names; TAK shows them as feed and source.
- TAK users that come back from SitaWare are dropped.

Format notes: [NFFI](../transformer/docs/references/nffi/NFFI.md), [symbology](../transformer/docs/references/symbology/SYMBOLOGY.md).

## Symbols

| In TAK | CoT type | Meaning |
|---|---|---|
| Friendly radar | `a-f-G-E-S-R` | Radar site from CAT-034 |
| Ground unit: blue, red, green | `a-f-G-U-C`, `a-h-G-U-C`, `a-n-G-U-C` | Friendly, hostile, neutral |
| Aircraft: blue, red | `a-f-A-M-F`, `a-h-A-M-F` | Friendly, hostile |
| Vessel: blue, red | `a-f-S-X-L`, `a-h-S-X-L` | Friendly, hostile |
| Sensor box: green, red | `a-n-G-E-S`, `a-h-G-E-S` | dronuradaras sensor, idle or detecting |
| Yellow aircraft | `a-u-A` | Air track with no ICAO address and no class |

Names of simulated targets start with `SIM`, exercise tracks with `EXERCISE`.
Aircraft with RU or BY ICAO addresses and vessels with RU or BY MMSI are hostile.
