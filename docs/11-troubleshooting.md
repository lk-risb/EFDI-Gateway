# 11. Troubleshooting

First run `scripts/health.sh`. Service logs are in `state/logs/<service>.log` and on the Logs page. Load `.env` with `set -a && source compose/.env && set +a`: a plain `source` does not export.

## Connections

### Zenoh connection failure

Symptom: `zenoh.ZError: Unable to connect to any of [...]`.

```bash
docker compose -f compose/docker-compose.yml ps zenoh-router   # router healthy?
echo $ZENOH_LOCAL_ENDPOINT                                     # expect tcp/127.0.0.1:7448
ls "$BUNDLE_DIR"/identity/*.pem                                # certificates exist? (BUNDLE_DIR is in compose/.env)
```

### A link to another router shows nothing, not even an error

| Cause | Fix |
|---|---|
| A container does not use the host's NetBird DNS (`network_mode: host` shares the network, not `/etc/resolv.conf`) | add `extra_hosts` entries to the compose service |
| The certificate identity does not match the endpoint's CA | choose endpoint and TLS identity together |

### Lookups fail with "Temporary failure in name resolution"

Services retry after 1, 2 and 4 seconds, then use the last good answer (under a day old; `compose/dns_retry.py`, `EFDI_DNS_RETRY=0` turns it off). Use resolvers that answer from your network. Do not edit `/etc/resolv.conf` by hand while NetBird manages it.

### The admin cannot open its local Zenoh session, the map is empty

The router log shows "Received a close message instead of an OpenSyn" on port 7448. The admin offered a `local` credential from `link-credentials.json` to a router with no `usrpwd`. Update the gateway, or remove the `local` entry (keep a copy) and restart the admin.

### An edge router shows no presence

Liveliness is a separate ACL message type. A router rendered before drops its tokens. Update the edge router, then `grep -c liveliness_token <POD_STATE_DIR>/zenoh/config.json5` on the edge must be 2 or more. Tokens must be under `<prefix>/<partner>/_meta/alive/<service>`.

### Upstream links or the edge access rule disappeared after a certificate apply

The apply renders the router config from the template. The render keeps the connect endpoints, ports, QUIC listener, edge routers and trusted peers. Anything added to `config.json5` by hand is lost. Restore `config.json5.last-known-good`, check it with a throwaway `zenohd`, restart the router. Put your endpoints and rules in the Router settings page fields.

### Two routers act as one NetBird peer

NetBird identifies a peer by the key in `/etc/netbird/config.json`, not the hostname. A RutOS backup restored on a second router copies it. On the clone only: stop NetBird, delete `/etc/netbird/config.json` and `/var/lib/netbird/state.json`, set a new setup key, start. Check `wg show wt0 public-key` differs, and give the peer its group. Never restore one router's backup onto another.

## TAK

### No tracks in ATAK

```bash
kill -0 $(cat $POD_STATE_DIR/.pids/tak_layer.pid) && echo running
ss -tn "( dport = :$TAK_PORT )"       # connection to TAK Server
```

Check `TAK_HOST`, `TAK_PORT`, `TAK_TLS` against the server.

### TAK gets nothing after services stop running as root

Symptom: the socket to port 8089 is open but the TLS handshake never starts (`ss -tin`: `bytes_acked:1`). Cause: the admin container (uid 10001) writes files the service user cannot read.

```bash
sudo scripts/service-perms.sh --dry-run   # show changes
sudo scripts/service-perms.sh             # or name the user: ... gateway1
scripts/start.sh --restore
scripts/service-perms.sh --check          # exit 1 if a file is still unreadable
```

### WinTAK crashes when a CoT event arrives

WinTAK 5.8 logs `SpatiaLiteDB::prepareStatement` for `cotevents`. A uid with an apostrophe breaks its SQL. The TAK layer percent-encodes uids: update and restart it.

### WinTAK draws polygons as outlines, or shows old shapes

WinTAK's stored content is stale. Use **Clear content** in WinTAK, then let the gateway redraw. Do this before you change `_LEVEL_ALPHA` in `tak_layer.py`.

### SitaWare units missing in ATAK, wrong icons or grey lines

The NVG import row in Runtime Control shows the last result. Log: `sitaware-nvg-bridge.log`. TAK picks an icon from the SIDC (`ground_unit.py`); unknown symbols get the generic friendly unit.

### A sensor marker has no Equipment > Sensor icon

ATAK/WinTAK do not categorize every affiliation and function pair (for example `a-u-G-E-S`). Use a type the client categorizes.

### The radar marker is missing

The radar has not sent CAT-34 I034/120, or the radar is hidden (Router settings page, "Radars shown on C2"). Enable I034/120, or set `CAT34_RADAR_LAT/LON` for a single radar.

## SitaWare

### Tracks do not appear in SitaWare HQ

```bash
tail -f $POD_STATE_DIR/logs/sitaware_layer.log
curl -u "$SITAWARE_HQ_NVG_USER:$SITAWARE_HQ_NVG_PASS" -o /dev/null -w '%{http_code} %{content_type}\n' \
  "http://127.0.0.1:${SITAWARE_HQ_NVG_PORT:-8088}${SITAWARE_HQ_NVG_PATH:-/nvg}"      # expect 200 application/xml
curl -ksS -u "$SITAWARE_HQ_NVG_USER:$SITAWARE_HQ_NVG_PASS" \
  "https://127.0.0.1:${SITAWARE_HQ_NVG_PORT:-8088}/healthz" | python3 -m json.tool
```

| `/healthz` or test | Meaning |
|---|---|
| `successful_requests` stays 0 | HQ has not reached the feed: routing or firewall |
| `unauthorized_requests` rises | wrong or old Basic credentials |
| HAProxy marks every gateway down | no gateway answers 200 on `/feeding`: read the lease lines in `sitaware_layer.log` |
| HQ shows Pending, requests succeed | NVG parsing or target layer |
| works only with `curl -k` | HQ does not trust the feed CA |

In the HQ NVG manager check: not paused, address is the gateway, target layer correct, **Latest replication** advances. Fix replication before you replace a layer.

### TAK users missing in force tracking (IP1 Client shows Connected, 0 objects)

```bash
tail -5 $POD_STATE_DIR/logs/ffi_layer.log        # or nffi_layer.log: a recent "connected to <host>:<port>"
```

| Check | Detail |
|---|---|
| Which feed | `ffi_layer` or `nffi_layer`, not both; each needs `FFI_LAYER_CONNECT` or `NFFI_LAYER_CONNECT` |
| Format | SitaWare 6.21 needs the 16-byte header and NFFI 1.3: `NFFI_LAYER_VERSION`, `NFFI_LAYER_FRAMING` |
| Who is sent | TAK clients with device, platform, team or role, a position other than 0,0, visible to the EFDI service account |
| Timing | clients send rarely; the bridge repeats every `TAK_INGEST_REPUBLISH_S` (30) s. Wait a minute |

### The SitaWare server connects and closes with no data

The IP1 Classic Server writes only to a host with a **contract**. In the NFFI and FFI Manager open the server's **No contracts**, **Create New**, and give the address SitaWare sees for the client. Test:

```bash
timeout 20 bash -c 'exec 3<>/dev/tcp/<sitaware-host>/<server-port>; head -c 64 <&3 | xxd'
```

A working server starts with `04 00 00 00` (NFFI) or `14 00 00 00` (FFI), then `<?xml`.

### A track is drawn as `?` or as a plain frame

SitaWare does not draw the numeric APP-6(D) individual symbol through FFI. Use `FFI_LAYER_SYMBOL_STANDARD=APP-6(B)` (default). For an old NVG object that stays, switch the layer off and on.

### A track appears twice

| Case | Cause and fix |
|---|---|
| TAK user twice in SitaWare | FFI and NFFI both send: run one |
| SitaWare track returns to SitaWare | tracks from `nffi-bridge`/`ffi-bridge` are not exported to NVG |
| TAK user returns into TAK | use a SitaWare source layer with only real force tracks |

### SitaWare Headquarters installer fails with MSI error 1603

Cause: SQL Server Express has server TCP/IP off. The log `C:\Distribution\Logs\SitaWareHQ-install.log` says `not configured to listen with TCP/IP`.

```powershell
$t = 'HKLM:\SOFTWARE\Microsoft\Microsoft SQL Server\MSSQL13.SQLEXPRESS\MSSQLServer\SuperSocketNetLib\Tcp'
Set-ItemProperty $t -Name Enabled -Value 1
Set-ItemProperty "$t\IPAll" -Name TcpPort -Value '1433'
Set-ItemProperty "$t\IPAll" -Name TcpDynamicPorts -Value ''
Restart-Service 'MSSQL$SQLEXPRESS' -Force
Set-Service SQLBrowser -StartupType Automatic; Start-Service SQLBrowser
Get-NetTCPConnection -LocalPort 1433 -State Listen
```

`MSSQL13` is SQL Server 2016. Drop empty `SitaWare` and `SitaWareHistory` databases if the next run complains. The installer writes the `sa` password to its logs: change it and delete the logs.

## Services

### Nothing reaches TAK or SitaWare after a reboot

The containers restart by themselves; the native services need the boot unit. Run `scripts/install-boot-unit.sh` once (install and update do it). Now: `EFDI_NONINTERACTIVE=1 scripts/start.sh --restore`.

### Duplicate process instances

```bash
./scripts/stop.sh
./scripts/start.sh
```

### A code fix or a removed service still appears

A running process keeps the old code. Restart it. For a `TypeError` that names a parameter absent from the source:

```bash
find compose transformer -name '__pycache__' -exec rm -rf {} +
# then restart every process that imports the module
```

### `pip install` fails with "externally-managed-environment"

Use the pod's venv. Never use `--break-system-packages`.

```bash
python3 -m venv compose/venv                      # only if it does not exist
compose/venv/bin/pip install -r compose/requirements.txt
```

### A bundle shows stopped while its children run

A bundle (for example ASTERIX) writes one pid file for each child. Check `state/.pids/asterix-cat*.pid`.

## WebUI and state files

### A bind-mounted state file is owned by the wrong user, not just badly mounted

Symptom: saving in the WebUI gives `[Errno 13] Permission denied` on `namespace-prefix`, `data-topic-prefix` or the TAK/SitaWare upload folders. The admin runs as uid/gid 10001. Run `scripts/health.sh`, choose 3, or:

```bash
chgrp 10001 "$POD_STATE_DIR/namespace-prefix" "$POD_STATE_DIR/data-topic-prefix"
chmod 664   "$POD_STATE_DIR/namespace-prefix" "$POD_STATE_DIR/data-topic-prefix"
chgrp 10001 "$POD_STATE_DIR/integrations/tak" "$BUNDLE_DIR/identity"
chmod 775   "$POD_STATE_DIR/integrations/tak" "$BUNDLE_DIR/identity"
```

### `OSError: [Errno 16] Device or resource busy` on apply

A single-file bind mount cannot be replaced by rename. The code rewrites it in place; update the gateway if you see this.

### Two different "Save" buttons

**Save and restart** at the bottom of the Router settings page applies router settings. Each Integration Settings card (Runtime Control) has its own Save that only writes its `.env` values.

### A form field silently accepts a value shaped completely differently than it needs

A bind address such as `SITAWARE_HQ_NVG_BIND` is a bare IP (`0.0.0.0` for all interfaces, `127.0.0.1` for local), never a URL; port and path are separate. A URL gives `socket.gaierror` at start. Check the stored value (`grep KEY compose/.env`).

### A feed rejects requests although it is reachable

The log says `rejected unauthorized request`. Set the same user and password on the client. For a short isolated test only: `SITAWARE_HQ_NVG_ALLOW_ANONYMOUS=1`.

### "No routers discovered yet" with "local router CA certificate is unavailable"

The pod has no router CA or policy signer mounted. The pod still records its own observed routers; managed trust is not ready until the files exist ([doc 12](12-zenoh-admin-gui.md)).

## Data

### No drone detections from dronuradaras

The bridge drops detections older than 300 s. Check freshness:

```bash
curl -s -H "Origin: https://dronuradaras.lt" https://radar-api.mainline.inc/api/v1/public/detections
```

### A drone marker duplicates instead of clearing

A sensor that gives a new id to the same object sends a delete for the old one. Check that the delete's uid equals the live track's uid and goes to the same topic as the live track (affiliation and domain).

### A marker jumps while the target stands still

The sensor's position or speed is noisy (for example poor antenna geometry), and TAK dead reckoning extends the error. Report it to the sensor operator with a stationary test.

### Tracks flash / disappear and reappear on a fixed cycle

The feed's stale time is shorter than the source refresh. Set the stale time (`SITAWARE_HQ_NVG_STALE_S`) at least twice the slowest refresh. Also check SitaWare's layer expiration and track persistence.

### The AARTOS HTTP block stops responding

On the laptop press **Play** and **Start System** in "DD Command center LIVE". The edge router on it reconnects by itself.

### RTMP video reconnects every few seconds

Errors such as `received type 3 chunk without previous chunk`. Check `netbird status --detail`: a `Relayed` connection adds jitter. Fix NAT or firewall on the sending side.

## Logs

Each log line starts with a local timestamp (`EFDI_LOG_STAMP=0` turns it off). One day: `grep -h '^2026-01-31' <file>.log`. Copy logs to your computer: `scripts/export-logs.sh [dest-dir]` (default `~/EFDI-logs`).
