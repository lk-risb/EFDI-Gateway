# 12. Web console (Zenoh Admin)

The console runs the pod without SSH: status, services, configuration, certificates and fleet.

## Setup and start

Set in `compose/.env`:

```bash
ZENOH_ADMIN_DB_USER=zenoh_admin
ZENOH_ADMIN_DB_PASSWORD=<random>
ZENOH_ADMIN_DB_PORT=5433
EFDI_DB_DATA_DIR=<local disk path>          # never a network or JuiceFS path
ZENOH_ADMIN_SECRET_KEY=<openssl rand -hex 32>     # 32 characters or more
ZENOH_ADMIN_FIRST_USER=admin
ZENOH_ADMIN_FIRST_PASS=<password>           # creates the first superadmin only when there is no account
```

```bash
cd compose && docker compose up -d zenoh-admin-db zenoh-admin zenoh-admin-proxy
```

Open `https://<host>:1414` (or `https://<host>`). Ports: `ZENOH_ADMIN_PORT` (1414), `ZENOH_ADMIN_HTTPS_PORT` (443). Caddy serves TLS with its own local CA: expect a browser warning ("A certificate that browsers accept" below removes it). The app itself listens on `127.0.0.1:8895` only. The console database is its own PostgreSQL container; back it up with `pg_dump`.

### A certificate that browsers accept

Put one file `console.pem` into `/etc/efdi/console/` on the gateway: the certificate, the certificates of its CA, then the key. It counts for the names and
addresses that are in it. Every other address still gets Caddy's own certificate. Owner `root`, mode `0600`.

The first time, restart the proxy. Video goes on, because it does not pass through the proxy:

```bash
docker restart efdi-pod-zenoh-admin-proxy
```

After each new file, without a restart:

```bash
docker exec efdi-pod-zenoh-admin-proxy caddy reload --force --config /etc/caddy/Caddyfile
```

A file that is not a certificate with its key is refused, and the old certificate stays. Do not restart the proxy with such a file: it does not start.
To go back, remove the file and restart the proxy. Gateway Sync works with both kinds. Update every gateway to a version with this chapter first: an older one
does not reach a console that changed to the new certificate until its own console restarts.

A computer accepts the certificate when it knows the root certificate of the CA. Get the file from the person who runs the CA and compare the fingerprint first:

```bash
openssl x509 -in root.pem -noout -fingerprint -sha256
```

| Where | How |
|---|---|
| Firefox, Zen | Settings, Privacy & Security, View Certificates, Authorities, Import. Choose the file and "Trust this CA to identify websites" |
| Chrome on Linux | `certutil -d sql:$HOME/.pki/nssdb -A -t C,, -n EFDI -i root.pem` (package `nss` or `libnss3-tools`), then start Chrome again |
| Windows: Chrome and Edge | as administrator: `certutil -addstore -f Root root.pem` |

## Login and roles

| Role | Can |
|---|---|
| `readonly` | Overview pages |
| `admin` | also Operate pages (view Router settings and Edge routers) |
| `superadmin` | also edit and restart, and all Administration pages |

All API routes need a login, except login and single sign-on, the branding files and the three router-signed calls (`/api/pki/enroll`, `/api/intent/fetch`, `/api/deploy-credentials/fetch`, rate limited). API docs are off unless `EFDI_API_DOCS=1`. OIDC single sign-on: set `OIDC_ISSUER`, `OIDC_CLIENT_ID`, `OIDC_CLIENT_SECRET`; `OIDC_ROLE_MAP` maps groups to roles (see `compose/.env.example`).

### Passwords and sessions

- Five wrong passwords lock the account for 15 minutes. This applies to login, Shell unlock, and a password or name change.
- A locked account gets the same answer as a wrong password. To unlock it earlier, a superadmin sets a new password for it.
- A session ends 30 days after the sign-in, even when you use it every day. It also ends when the account is deactivated.
- Single sign-on: each renewal (about every 15 minutes) asks the identity provider. A user that it refuses must sign in again. If the provider does not answer, the session stays. The session also ends when the provider's own session or refresh token expires, for example after its idle limit.
- Some providers give a refresh token only with `offline_access` in `OIDC_SCOPES`. Without that token, a single sign-on session ends after 12 hours.
- A failed single sign-on returns to the login page with `?error=oidc`, `disabled` or `provider`. The reason is in the admin container log.

## Layout

A top bar, and a sidebar grouped as **Overview**, **Operate** and **Administration**. A switch **EFDI | Cluster** changes to the read-only cluster view. **WebUI Settings** (account menu) holds branding (superadmin), appearance, refresh interval and theme. The sidebar shows the version from `git describe` (`APP_VERSION`).

A save does not write old values over a newer change. If someone else, or another gateway, changed the settings after your page loaded them, the console refuses the save (409) and writes nothing. Reload the page, then make your change again. This applies to Router settings, the raw config, release rules, release signers, the gateway list and the fleet intent. The Integrations tab sends only the settings that you changed. Media server settings, branding, service selection and the declared release have no such check.

## Overview pages

### Dashboard

Host health (CPU, RAM, disk, load, network), core services, a small topology, subscribers, queryables, connected routers, data volume per feed (rate, LOW, HIGH, SILENT), policy signer warning (under 10 days), stale edge routers.

**Vulnerabilities**: Trivy checks images and pinned dependencies once a day and on **Scan now** (admin). HIGH and CRITICAL only; it never blocks. Trivy must be on the host and needs its database (`TRIVY_SKIP_DB_UPDATE`, `TRIVY_CACHE_DIR`). Result: `${POD_STATE_DIR}/vuln/last.json`.

### Topology

The routers this pod observes and their links, on a full-screen map (pan, zoom) with three views: **Device** (one device, its connections and what they reach), **Layers** (edge routers, gateway and C2 systems, upstream routers) and **Mesh**. Selecting a card shows details and traffic. Admins can set a display name (kept on this pod only). Expected but unheard edge routers show dashed grey. Routers are named by NetBird peer (`netbird status`); names and addresses are not published.

The dashes on a link move the way most data goes; a quiet link stands still, and pointing at it shows both rates. A C2 system that gets our picture is always drawn as fed: TAK Server also sends our own tracks back. A router's name comes from `${POD_STATE_DIR}/zenoh/device-names.json` (`{"192.0.2.65": "router-a"}`, optional), then from NetBird; without either, the map shows its router ID.

A selected card shows its downstream: C2 push and pull (average over 150 s), and the UDP streams into an edge router (reported by the router, unsigned).

### Live traffic

(admin) What the local router carries now, kept in memory: events per second, busiest feeds, distinct keys in 24 h and new keys per hour, and a live list. A row opens a payload view (4 kB). Payloads of keys with `raw`, `ctl`, `_meta`, `_history`, `_backfill` or `@` are never kept.

| Panel | Shows |
|---|---|
| Edge routers | events and bytes per listed edge; "nothing heard" for a silent one |
| History | messages per hour per feed |
| Latency per stage | median, p95, worst, against a 2 s budget. `fabric:` includes the clock difference. SitaWare fetch rows are grey: they are not our delay |
| Bandwidth, Network requirement | kbit/s per feed; busiest hour and second for link planning (add 20 %) |
| Peer feeds | per peer: samples, kinds, undecoded |

API: `/api/flow/*`, `/api/latency`, `/api/peers`.

**Topics** tab (every role): registered and observed topics. **Register all published (N)** (superadmin) registers every observed key except those with `raw`, `ctl`, `_meta`, `_history`, `_backfill` or `@`. It is this gateway's local catalog only.

### Terminal

The drone video wall (WebRTC tiles from mediamtx). The video signalling goes through Caddy behind the login. Video media (UDP 8189) and RTSP (8554) are not behind the login.

### Applications and Cluster

**Applications**: tiles that open other management tools; admins add, edit and remove them (`/api/app-links`). The dot shows if the address answers within 3 s. **Cluster**: read-only view of a Kubernetes cluster (`/api/cluster`).

## Gateways (Operate)

Tabs: **Status** (version, **Update gateway now**, health check, logs, the other gateways), **Gateway Sync**, **Backups** and **Maintenance** (one-time certificate token, **Roll back gateway**, **Patch gateway OS**).

### Gateways managed as one

Gateways of one prefix are equals. They share the gateway list, Edge routers, Partners, Shared keys, fleet intent, release rules, release signers, TAK server rows and local accounts. Certificates, addresses, Trusted peers, Gateway peers, Upstream limits, SitaWare rows and history stay local.

1. On an existing gateway add the new one (certificate name = console address).
2. On the new gateway enter an existing member and choose **Join an existing group**. It takes that gateway's settings and accounts.

Changes made on two gateways before they talked (at the same time, or while cut off) are both kept. Only a setting changed on both is lost on one: the higher `(version, origin)` wins, but a removal or a deactivated account always wins. The replaced document is kept (last five) and the card says so. While a gateway takes a member's settings it refuses a save (409): reload the page and save again. An account or a release rule that one gateway cannot hold (a single sign-on account with the same name, a C2 target it does not have) stays in the group. A gateway more than 16 versions behind, or one on older code, takes the newer document whole. Update all gateways before a new one joins. Each card row shows version, services, router, disk, days left on certificates, what it feeds and translates, and buttons Update, Roll back, OS patch, Restart services, Health check.

To mirror gateways without the swarm, list each other under **Gateway peers** on the Router settings page.

### Releases

1. Once: paste the line that `tools/release.sh` prints into **Release signers**. The gateway and every edge router store it as `allowed_signers`.
2. On your computer: `tools/release.sh`, then put the tag into Fleet intent.

`update.sh --to <tag>` refuses a tag without a signers file or with a wrong signature. After canaries confirm, the gateway updates itself in `GATEWAY_UPDATE_WINDOW` (default `02:00-05:00`, or `always`); a failed tag is not tried again (`logs/gateway-update.log`).

Once a day the gateway looks for new releases of the Gateway, Edge and T2. The Gateways page shows the newest ones, and ntfy sends one message for each. It installs nothing. It asks the git server the gateway was cloned from, so your own server works too. `RELEASE_SOURCES` (Runtime Control) names other addresses, or `off`.

### Backups and host jobs

- **Backups**: **Back up now** with a passphrase (12+ characters, asked each time, never stored). **Restore** stops services and console while it runs. `BACKUP_DIR`, `BACKUP_SCP`; runs `scripts/backup.sh`.
- **Health check**, **Download all logs** (up to 500 MB), **Make token** (`scripts/pki/new-token.sh`; the provisioner password is typed by its holder, used once, never stored).

## Edge routers (Operate)

Tabs: **Routers**, **Commands**, **Rollout**, **Setup**. The old address `/fleet` opens this page.

### Routers

Asks each listed edge for `status` every 5 minutes. Declare a release tag (`PUT /api/fleet/declared`). Verdicts: `ok`, `behind`, `updating`, `update-failed`, `silent` (15 min), `no-report`, plus clock warnings. `clock-behind` means the router booted with a clock behind the last time it saw; set its clock. More than 120 s difference is `clock-skew`.

### Commands

**One router** (superadmin) sends a signed command to an edge router. Actions: `status`, `config` (`KEY=VALUE` lines, up to 10; the edge changes only allowed keys and keeps a backup), `restart` (one service), `restart_pod`, `reboot`, `logs` (up to 500 lines), `exec` (1 to 900 s, output cut at 16 kB), `update` (a tag or `rollback`), `self_destruct` (one router, type `WIPE <hostname>`; never a fleet job). Commands are signed, carry a counter, expire after 5 minutes and are audited. `update` answers `started`; check `status` for `last_update` and `version`. The API is `POST /api/edge-control/send` (`{"target","action","args"}`).

After a wipe, remove the router from Edge routers and its NetBird peer. The gateway has no remote wipe.

**Many routers**: a job sends one action to many edge routers, in batches (`batch_size` 5). It halts when more than `max_fail_pct` (20) of answering routers fail. A silent router is `offline`, not failed. `status`, `logs`, `config` are retried; `restart`, `exec`, `update`, `reboot` are not. A changing action needs `confirm` equal to the number of targets. After `update`, `restart`, `reboot` each router must confirm by `status` (15 min, 90 s, 5 min). `PUT /api/fleet/sites` puts routers in sites: a job that takes a router down then sends to one router per site. API: `/api/fleet/jobs`.

### Rollout: fleet intent (pull)

One signed, versioned document: settings for all, and optionally a release tag with canary routers. Routers fetch it (about every 5 minutes) and apply it themselves. The release goes to canaries first, then in waves (**Wave size**, default 10 %). The next wave opens when the admitted routers that answer are healthy on the release and at least **Confirmed before next wave** (50 %) of all admitted confirmed. Silent routers are not waited for. A failed update halts the rollout and only that router is told to roll back; save a new intent to restart.

**Release signers** is on the Setup tab. The buttons for the gateway itself are on the Gateways page.

### Setup: register, approvals, credentials

| Card | What you do |
|---|---|
| Router register | lifecycle `issued`, `in_transit`, `delivered`, `enrolled`, `suspected_lost`, `revoked`. Not enrolled in 14 days: revoked. Revoked is final; the router gets no intent and no credential |
| Edge routers needing a decision | a valid unlisted router that asked: **Approve** adds `<prefix>/<name>` to Edge routers (normal apply and rollback); **Reject** hides it. Routers silent for `stale_edge_days` (14) are offered for removal |
| Deploy credentials | Git host, user and a READ-ONLY token for routers. Stored mode 0600, never shown again; served only to a listed `-edge` router with its own certificate. Routers need `GATEWAY_WEBUI_URL` |

**The list from git.** A program on the host can write the certificate names of edge routers to `${POD_STATE_DIR}/zenoh/edges-from-git.json` (a JSON list:
`["a1b2c3-edge"]`, group 10001, mode 0640). The gateway looks every minute, adds `<prefix>/<name>` for each new name and takes off each name that left the file:

- One apply for all changes, so the router restarts once. An equal list restarts nothing.
- An entry that was never in the file stays. A name in the file belongs to the file, also when the router was approved by hand before.
- A name that is not a whole certificate name (`<name>-edge`) refuses the whole file, and the list stays as it was.
- A router that a person cut or revoked here stays off while the file still names it. The Dashboard and ntfy name it. Take it out of git too:
  a gateway that is installed new or restored does not know of the cut, lists the router again, and Gateway Sync carries the entry to all gateways.
- A failed apply is tried again after 10 minutes, then after longer waits. `edges-from-git.taken.json` beside the file says what was done.

A router that leaves the list, by hand, by Cut, by revoking or because git no longer names it, is stopped:

- The gateway's router refuses its sensor data at once.
- Each inventory round (5 minutes, the first one at once) orders it to stop sending, also behind a T2. A router that was off gets the order when it is back.
- Removed by hand, it sends again once it is approved again. After Cut or a revoke the name is final. Edge releases up to v0.1.0 do not know the order.
- ntfy reports a router that is heard but did not confirm, and one that another gateway still lets send.

A revoked router still listed, or in NetBird, an unlisted `*-edge` peer and an old CRL are reported by ntfy.

## Router settings

A config save renders `examples/zenoh-router.json5.tmpl`, checks the result with the pinned `zenohd`, writes it, restarts the router and restores the previous config if the router is not healthy. It changes nothing for the services until you restart them, except the namespace and local port, which are also written to `compose/.env`.

| Field | Effect |
|---|---|
| Local mTLS port / Local TCP port | 7447 / 7448 (plaintext, local only) |
| Enable QUIC listener, QUIC port | 7449/udp |
| Enable MQTT listener, MQTT bind | see below |
| Fabric endpoints | routers this pod dials (`tls/<host>:<port>`); drag to order, first is primary |
| Org namespace prefix, Partner namespace | data root `<prefix>/<namespace>`; the other side's access rules must allow it. Gateways must never share a root |
| Inbound namespace | where the fabric publishes to this pod |
| Verify name on connect | check the router certificate name |
| Link lease (ms), Keep-alives per lease | 0 keeps Zenoh defaults; saving re-dials all links |
| Edge routers | one root per line, last segment `<name>-edge`; send-only |
| Trusted peers (strict mode) | certificate names that keep full access. With Edge routers listed it must be filled |
| Gateway peers | `name[: endpoint]`; mirror each other |
| Partners (read-only) | `name` or `name: air/**, land/**` |
| Upstream limits | `name: out=raw/**, ctl/**; in=_meta/**` |
| Swarm routers (new EFDI root) | `tls/<address>:7447` dialled with the swarm certificate in `zenoh/tls/swarm/` |
| Shared keys (to a partner) | keys a partner may receive |
| Storage plugin loading | off: no last value on `get()` |

Not editable here (edit `zenoh/config.json5` by hand): `access_control.enabled`, `default_permission`, `enable_mtls`.

### Access rules

The access list is generated from these fields. A deny wins over an allow.

- **Edge routers** publish only under their root, answer queries and listen on `<root>/ctl/cmd`. They receive none of this pod's data. With two or more, edge mesh rules let each carry the others' data: list only equally trusted routers. No edge certificate may write a command key.
- **Edge routers behind a T2** are listed by their full root, `<prefix>/<T2>/<name>-edge`, where `<T2>` is `<unit>-inter` (for example `u1-inter`) or `inter<N>`. They never dial this gateway (the map shows them with `through <T2>`): no certificate subject, no mesh, no release rollout. Their data arrives from the swarm; the gateway sends `<root>/ctl/cmd` there and refuses a command written from below. An unlisted one waits on the Edge routers page from its presence (`behind: <T2>`); approve it with its full root. Register and revoke it by the full root. Removing it here does not remove it at the T2. With Gateway Sync, a new one is listed only after every member has reported (in a sync round) a version that knows these names.
- **Trusted peers** (strict mode): listed names keep full access; any other certificate gets nothing. A listed upstream router may also deliver partner keys, but cannot write into this pod's own root. Names ending in `-edge` are not allowed. A missing upstream name cuts the uplink.
- **Partners** may read the data root (or their scope) and write only `<inbound>/<name>/**`. The router matches a certificate by name only: a second trusted CA can issue a partner's name. The page warns. Use one router per partner CA.
- **Upstream limits** deny `put`, `delete`, `reply` and liveliness for the listed prefixes (`raw`, `ctl`, `_meta`, `_history`, `_backfill`; anything covering track views needs `; confirm-tracks`). Save shows which keys of the last 24 h each limit would stop: read it before saving.
- **Gateway peers** carry everything the swarm may bring, in both directions: Zenoh sends data over one path only, and that can be this link. So the raw data and status of edge routers, partner data, Shared keys and signed commands cross it. Never writes into the own root, `raw` and `ctl` of a gateway itself, `_history` or `_backfill`. Raw data of the edges then also uses the line between the sites.
- **Leases**: `<prefix>/_lease/**` is liveliness only and lets gateways agree who feeds. The swarm router needs the same rule.
- A certificate name is matched exactly, never by pattern. `gateway<N>` and `<name>-edge` are the naming rule; update edge routers before you change a gateway name.

A partner agreement digest and CA fingerprints are shown under Partners (`GET /api/config/partners/agreement`). Read them to the partner and compare.

| Tool | What it does |
|---|---|
| Widening or narrowing | Validate and Apply list what the change widens (red) or narrows (green) |
| Why is this key allowed or blocked | name, key, link type: the decision and the rule (`POST /api/config/why`) |
| Reason and end date | for each partner, limit or release rule; warnings only |
| Cut now | removes one partner or edge router at once: reason and `CUT <name>`; edge register entry revoked. Revoke the certificate at the CA; behind a T2, run `remove-edge.sh` there |

Limits: 128 fabric endpoints, 128 Trusted peers.

The page also has **Radars shown on C2**, **JSON sensors** and **Onward release (C2)** ([doc 08](08-integrations.md)). A certificate apply keeps endpoints, ports, edge routers and trusted peers, but drops hand-added lines in `config.json5`.

### MQTT listener

Off by default. MQTT topics become `<data root>/raw/mqtt/<topic>`.

1. `scripts/install-mqtt-plugin.sh` (pinned version and checksum, into `${POD_STATE_DIR}/zenoh/plugins`).
2. Config: **Enable MQTT listener**; bind default `127.0.0.1:1883`.
3. Apply.

Warning: the pod ACL does not check MQTT clients, and the listener has no login or TLS. Data under `raw/mqtt/` can reach TAK and SitaWare. Keep it on loopback or behind a firewall or NetBird policy.

## Runtime Control

Start, stop, restart and read logs of each bridge, translator and output; choose the set that starts after a restart. Actions call `start.sh`/`stop.sh` through `admin-control` on `127.0.0.1:18896` (`EFDI_CONTROL_TOKEN`).

The **Integrations** tab edits `.env` keys per integration, the SitaWare rows and the TAK server rows. Passwords are write-only. Restart the affected service after a save. The namespace and local endpoint are set only on Router settings. `./scripts/dev.sh up` moves the dev agent to port 18896 if 8896 is busy.

## Administration (superadmin)

| Page | What you do |
|---|---|
| Admin Users | accounts and roles |
| Certificates | tabs Status, Replace certificates, Enrollment (invitations) |
| Changes | history of config revisions: applied, rejected, rolled back |
| Logs | live logs of services |
| Shell | audited shell in the router container |
| Audit Logs | privileged actions; pruned after `AUDIT_RETENTION_DAYS` (365, 0 keeps all) |

At most 8 log views and 2 shells per user.

### Certificates

The **Installed now** box shows issuer, subject, validity, SANs, fingerprint and whether the key matches (never the key).

**Ask the CA directly.** The holder of the step-ca provisioner password runs:

```bash
scripts/pki/new-token.sh <ca-url> <root-fingerprint> <name>     # EFDI_STEP_EXTRA_SANS for more names
```

Then on Certificates, tab **Replace certificates**, "Or ask the certificate authority directly": CA URL, root fingerprint, token. The pod makes its key, checks the CA root, applies the certificate and sets `EFDI_STEP_CA_URL` so `cert-renewer` renews it. Back up first (`scripts/backup.sh`). Edge routers use one token each with `scripts/pki/request-cert.sh` or the installer.

`cert-renewer` renews a certificate when a third of its life is left (30 days: from day 20; `EFDI_STEP_RENEW_BEFORE_SECONDS` sets another time) and restarts the router and admin. `EFDI_STEP_CA_URLS` lists more node CAs; a silent CA is skipped, a refusal is final. Revoke on every CA. The router checks CRLs only with `revocation_list` set ([doc 03](03-bootstrap-and-install.md)); each CA's `crl.idpURL` must match a URI in the certificate's CRL Distribution Points.

**Policy signer and router CA** (needed for managed trust, signed topology and router invitations; without them `/api/pki/status` says not ready):

```bash
scripts/pki/init-router-ca.sh <router-namespace> <root-cert> <root-key> "${POD_STATE_DIR}/pki"    # offline; keep the root key offline
scripts/pki/init-policy-signer.sh <prefix>/<namespace> "${POD_STATE_DIR}/pki/router-ca-cert.pem" \
  "${POD_STATE_DIR}/pki/router-ca-key.pem" "${POD_STATE_DIR}/pki"
```

Set `EFDI_ROUTER_CA_CERT_PATH`, `EFDI_ROUTER_CA_KEY_PATH`, `EFDI_ROUTER_CA_CHAIN_PATH`, `EFDI_POLICY_SIGNER_CERT_PATH`, `EFDI_POLICY_SIGNER_KEY_PATH`, `EFDI_STEP_CA_STATE_PATH`, then `./scripts/stop.sh admin-control && ./scripts/start.sh --service admin-control`.

The signer lives **30 days** and is not renewed by itself (`health.sh` warns under 10 days). Move the old files aside, run the script again into a new directory, copy cert (mode 644) and key (640), owner `root:10001`, and restart the admin container: it mounts each file singly. A signer issued by a node CA with a path length (SAN `spiffe://<trust domain>/router/<data root>` only, name `<gateway>-policy1`) is renewed by `swarm-cert-renewer`.

If your issuing CA has `pathlen:0`, make the router CA from a CA that allows one level below it. A router CA cannot then delegate further CAs.

**Invitations.** Create a single-use invitation for a router namespace (depth 0 for an edge router), then on the router:

```bash
scripts/pki/enroll-router.sh https://<gateway>:1414 <router-namespace> "${BUNDLE_DIR}/identity" "${POD_STATE_DIR}/pki"
```

Keys never leave the router.

**Swarm certificate.** `scripts/pki/request-cert.sh` with a one-time token writes it into `zenoh/tls/swarm/` (`connect-cert.pem`, `connect-key.pem`, `efdi-ca-root.pem`). `swarm-cert-renewer` renews it from 10 days left (`EFDI_SWARM_CA_URL`, `EFDI_SWARM_CA_URLS`). `health.sh` warns under 6 h. Add the router names to Trusted peers and a limit such as `<router>: out=raw/**, ctl/**, _meta/**, _history/**, _backfill/**`.

## Other checks

- `scripts/start.sh` runs `config_check.py` on `compose/.env`; `EFDI_CONFIG_STRICT=1` stops the start.
- TAK send queue: `TAK_QUEUE_MAX_BYTES` (64 MiB); the oldest events drop first.
- Run `tests/smoke/loopback.sh` before you deploy access rule changes.
