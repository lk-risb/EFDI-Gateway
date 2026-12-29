# 09. TAK and SitaWare with Zenoh

The directions are independent. Set up the ones you need, then select their services in `./scripts/start.sh`. Full TAK and SitaWare setup: [doc 06](06-atak-and-sitaware-setup.md).

| Direction | Service |
|---|---|
| Zenoh to TAK | `tak_layer` |
| TAK to Zenoh | `tak-bridge` |
| Zenoh to SitaWare | `sitaware_layer` (NVG feed; SitaWare polls) |
| SitaWare to Zenoh | `sitaware-nvg-bridge` |

Keep every adapter on the local router: `ZENOH_LOCAL_ENDPOINT=tcp/127.0.0.1:7448`. Only the router uses `ZENOH_FABRIC_ENDPOINT` (or the JSON array `ZENOH_FABRIC_ENDPOINTS`). Records from a C2 system go under your own namespace.

## TAK Server, both directions

```dotenv
TAK_HOST=<tak-server>
TAK_PORT=8089
TAK_TLS=1
TAK_TLS_SERVER_NAME=<dns-san-in-the-tak-server-certificate>
TAK_CERT=<path>/efdi-bridge.pem
TAK_KEY=<path>/efdi-bridge-key.pem
TAK_CA=<path>/tak-ca.pem
```

- Use TAK-issued credentials. The Zenoh certificate does not work with TAK Server.
- If the server certificate has another DNS name, set `TAK_TLS_SERVER_NAME`. Do not turn name verification off.
- On TAK Server, make a dedicated user (not a person's), give it the mission groups to publish to and to watch, and export its certificate, key and CA.
- `tak_layer` only sends. Add `tak-bridge` for the way back. The bridge marks what it reads as TAK ingress, so it is not sent back.

## SitaWare

For the NVG feed set in `compose/.env`:

```dotenv
SITAWARE_HQ_NVG_ENABLE=1
SITAWARE_HQ_NVG_BIND=<address SitaWare reaches>
SITAWARE_HQ_NVG_PORT=8088
SITAWARE_HQ_NVG_PATH=/nvg
SITAWARE_HQ_NVG_USER=<feed user>
SITAWARE_HQ_NVG_PASS=<password>
SITAWARE_HQ_NVG_TLS_CERT=<path>
SITAWARE_HQ_NVG_TLS_KEY=<path>
```

In SitaWare HQ: **SitaWare Communication → NVG → NVG Import Subscriptions**. Create the `EFDI Live Tracks` NVG layer first, then the subscription:

| Field | Value |
|---|---|
| Remote Endpoint | `https://<gateway>:8088/nvg` |
| Target Layer | EFDI Live Tracks |
| Request NVG periodically | yes |
| Polling Interval | 10 seconds |
| Reconnect Delay | 90 seconds |
| Authentication | enabled, the feed user |

Trust the CA of the feed certificate in Windows.

The way back: add the HQ's NVG 2.0 export URL in Runtime Control, Integration settings (the URL is a password). SitaWare has no REST call for unit positions. Force tracks use NFFI or FFI (`nffi_layer`, `ffi_layer`, `nffi-bridge`, `ffi-bridge`).

## Check

| Check | Expected |
|---|---|
| TAK Server client list | the EFDI identity is connected |
| TAK or SitaWare map | tracks appear |
| [Live traffic page](12-zenoh-admin-gui.md) | keys under your namespace |

The router ACL is scoped to namespaces, not to people or personas.
