import { KeyRound, MapPinned, Network, Radar, Router, ShieldCheck, Video, Waypoints, Wifi } from 'lucide-react'

// `list`: a comma-separated value edited as rows (add and delete), `pairs` rows are `first=second`, `items` rows are single values.
export type Field = { key: string; label: string; secret?: boolean; placeholder?: string; help?: string; list?: 'pairs' | 'items'; listPlaceholder?: [string, string] }
export type FieldGroup = { title: string; icon: typeof Router; description: string; fields: Field[] }

export const FIELD_GROUPS: FieldGroup[] = [
  { title: 'Router and namespace', icon: Router, description: 'Only what the Router settings page does not hold. The namespace, its prefix and the router ports are set on Router settings (the namespace name is also bound to the certificate), so the router and the services always agree.', fields: [
    { key: 'EFDI_OVERLAY', label: 'Mesh VPN', placeholder: 'netbird', help: 'netbird, tailscale or none. Chosen at install. The WebUI only shows fields of the VPN named here (Tailscale fallback addresses for tailscale, none of them for netbird).' },
    { key: 'RELEASE_SOURCES', list: 'pairs', listPlaceholder: ['EFDI-Edge', 'https://git.example.org/efdi/EFDI-Edge.git'], label: 'Where to look for new releases', placeholder: 'EFDI-Edge=https://git.example.org/efdi/EFDI-Edge.git', help: 'Leave EMPTY: once a day, the git server this gateway was cloned from. Other addresses by name, or off = never. It only tells you; nothing is installed.' },
    { key: 'ZENOH_LOG', label: 'Router log level (restart required)', placeholder: 'info', help: 'One of: error, warn, info, debug, trace. Takes effect on the router’s next restart.' },
  ] },
  { title: 'Fabric presets', icon: Waypoints, description: 'One-click "Switch fabric" options shown on the Router settings page. Changing these changes what appears as a pill there, not the currently active connection.', fields: [
    { key: 'EFDI_LOCAL_FABRIC_LABEL', label: 'Preset label', placeholder: 'Local fabric', help: 'Display name for the pill button on the Router settings page.' },
    { key: 'EFDI_LOCAL_FABRIC_ENDPOINTS', label: 'Preset endpoints (JSON array)', placeholder: '["tls/zenoh1.example.org:7447"]', help: 'A JSON array of strings, even for one endpoint — e.g. ["tls/zenoh1.example.org:7447"]. Not a bare hostname.' },
    { key: 'EFDI_LOCAL_FABRIC_PROFILE', label: 'Preset TLS profile', placeholder: 'efdi', help: 'Must match one of the named TLS profiles on the Router settings page (efdi or plaintext) — not a file path.' },
  ] },
  { title: 'TAK and CoT', icon: MapPinned, description: 'Authenticated CoT feed to the TAK Server over mTLS.', fields: [
    { key: 'TAK_HOST', label: 'TAK Server hostname / IP', placeholder: 'tak.example.org' },
    { key: 'TAK_HOST_FALLBACK', label: 'TAK fallback hostname / IP', help: 'Tried if the primary host is unreachable — leave blank if there is only one path to the TAK Server.' },
    { key: 'TAK_HOST_TAILSCALE', label: 'TAK Tailscale fallback IP', placeholder: '100.x.x.x', help: 'Tried last, over the Tailscale mesh. Shown only when the mesh VPN is tailscale.' },
    { key: 'TAK_PORT', label: 'TAK Server TLS port', placeholder: '8089' },
    { key: 'TAK_TLS', label: 'TAK TLS enabled (1/0)', placeholder: '1' },
    { key: 'TAK_TLS_SERVER_NAME', label: 'TAK certificate DNS name', placeholder: 'takserver', help: 'The name on the TAK Server’s certificate (SAN), for hostname verification — not necessarily the same as TAK_HOST.' },
    { key: 'TAK_CA', label: 'TAK CA certificate path', placeholder: '/path/to/ca.pem', help: 'Uploading a package below writes these three files and fills the paths.' },
    { key: 'TAK_CERT', label: 'TAK client certificate path', placeholder: '/path/to/cert.pem' },
    { key: 'TAK_KEY', label: 'TAK client key path', placeholder: '/path/to/key.pem', secret: true },
    { key: 'TAK_INGEST_PORT', label: 'TAK ingest port (TAK users into the fabric)', placeholder: 'same as TAK Server TLS port', help: 'Leave blank to read the TAK Server the same way the TAK layer writes to it (mTLS on the TLS port, the service account certificate). TAK’s plaintext port 8087 is loopback-only on the TAK VM.' },
    { key: 'TAK_INGEST_TLS', label: 'TAK ingest TLS (1/0)', placeholder: 'same as TAK TLS enabled' },
    { key: 'TAK_INGEST_CERT', label: 'TAK ingest certificate path', placeholder: 'blank = the TAK certificate above', help: 'Only if the ingest should use a certificate of its own; its TAK user must be in the group of the TAK clients, or it sees only its own CoT.' },
    { key: 'TAK_INGEST_KEY', label: 'TAK ingest key path', placeholder: 'blank = the TAK key above', secret: true },
    { key: 'TAK_INGEST_CA', label: 'TAK ingest CA path', placeholder: 'blank = the TAK CA above' },
  ] },
  { title: 'FFI feed for SitaWare (TAK users)', icon: Network, description: 'ffi_layer: the same feed as the NFFI one, written as the APP-11(D) FriendlyForceInformation message (SitaWare 6.21 writes it as FFI), which can carry the numeric APP-6(D) dismounted individual. FFI is the newer format and the one to use by default; the NFFI feed below is the older one. Run one of the two against a client, not both.', fields: [
    { key: 'FFI_LAYER_CONNECT', label: 'SitaWare client to connect out to (host:port)', placeholder: '10.0.0.5:8093', help: 'The SitaWare machine and the port of its IP1 Client (the form has a port, no host); the layer connects out and keeps reconnecting.' },
    { key: 'FFI_LAYER_SYMBOL_STANDARD', label: 'Symbol standard of the FFI messages', placeholder: 'APP-6(B)', help: 'APP-6(B) sends the 15-character letter symbol; APP-6(D) sends the 20-digit dismounted individual. Restart the ffi_layer service after a change.' },
    { key: 'FFI_LAYER_RECONNECT_S', label: 'Seconds between connection attempts', placeholder: '10' },
    { key: 'FFI_LAYER_PORT', label: 'FFI feed listen port (only if SitaWare dials in)', placeholder: '8093' },
    { key: 'FFI_LAYER_BIND', label: 'FFI feed bind address', placeholder: '127.0.0.1', help: 'The one address SitaWare reaches (the VPN address); the feed has no login or encryption.' },
    { key: 'FFI_LAYER_ALLOW', label: 'FFI feed allowed source addresses', placeholder: '10.0.0.5' },
    { key: 'FFI_LAYER_STALE_S', label: 'Drop a track after (seconds)', placeholder: '600' },
    { key: 'FFI_LAYER_REFRESH_S', label: 'Re-send every track every (seconds)', placeholder: '30' },
  ] },
  { title: 'NFFI feed for SitaWare (TAK users)', icon: Network, description: 'nffi_layer: the TAK users as NFFI friendly-force tracks, written the way SitaWare 6.21 writes NFFI itself. SitaWare’s NFFI and FFI Manager has an IP1 Client with a port and no host, so the layer connects out to that port: create the client in SitaWare, then set its address here and start the nffi_layer service. Run this or the FFI feed below against a client, not both.', fields: [
    { key: 'NFFI_LAYER_CONNECT', label: 'SitaWare NFFI client to connect out to (host:port)', placeholder: '10.0.0.5:8093', help: 'The address of the SitaWare machine and the port set in its NFFI IP1 Client (that form has a port and no host, so the layer connects to it). Comma-separated for several. The service does not start without this or the listen port.' },
    { key: 'NFFI_LAYER_VERSION', label: 'NFFI version of the documents', placeholder: '1.3', help: '1.3 is what SitaWare 6.21 writes itself; use 1.4 for a SitaWare that expects it. Restart the nffi_layer service after a change.' },
    { key: 'NFFI_LAYER_FRAMING', label: 'How each NFFI document is written on the socket', placeholder: 'ip1', help: 'ip1 (SitaWare’s 16-byte header in front, as its own NFFI server writes it), xml (XML declaration, newline after), nodecl (no declaration), length (4-byte length in front) or nul (a 0 byte after). Restart the nffi_layer service after a change.' },
    { key: 'NFFI_LAYER_HEADER_SYSTEM', label: 'NFFI/FFI header: system number (0-255)', placeholder: '0', help: 'Byte 8 of the 16-byte header. 0 (unset) is what SitaWare 6.21 accepts. Untested on other versions. Restart the nffi_layer and ffi_layer services after a change.' },
    { key: 'NFFI_LAYER_HEADER_SUBSYSTEM', label: 'NFFI/FFI header: subsystem number (0-255)', placeholder: '0', help: 'Byte 9 of the 16-byte header. 0 (unset) is what SitaWare 6.21 accepts.' },
    { key: 'NFFI_LAYER_HEADER_COUNTRY', label: 'NFFI/FFI header: country, ISO 3166 numeric (0-1023)', placeholder: '0', help: 'Bytes 10-11 of the 16-byte header, e.g. 440 for Lithuania. 0 (unset) is what SitaWare 6.21 accepts.' },
    { key: 'NFFI_LAYER_RECONNECT_S', label: 'Seconds between connection attempts', placeholder: '10' },
    { key: 'NFFI_LAYER_PORT', label: 'NFFI feed listen port (only if SitaWare dials in)', placeholder: '8093', help: 'Leave blank when the layer connects out. Otherwise SitaWare connects here; bind it to the VPN address only.' },
    { key: 'NFFI_LAYER_BIND', label: 'NFFI feed bind address', placeholder: '127.0.0.1', help: 'The one address SitaWare reaches (the VPN address), not 0.0.0.0: the feed carries live TAK positions and has no login or encryption.' },
    { key: 'NFFI_LAYER_ALLOW', label: 'NFFI feed allowed source addresses', placeholder: '10.0.0.5', help: 'Comma-separated addresses that may connect, normally the SitaWare machine. Blank lets anything that reaches the port connect.' },
    { key: 'NFFI_COUNTRY', label: 'Country code in the track source (3 letters)', placeholder: 'XXX' },
    { key: 'NFFI_LAYER_STALE_S', label: 'Drop a track after (seconds)', placeholder: '600' },
    { key: 'NFFI_LAYER_REFRESH_S', label: 'Re-send every track every (seconds)', placeholder: '30' },
  ] },
  { title: 'SitaWare tracks into TAK (NFFI / FFI bridges)', icon: Network, description: 'The way back: nffi-bridge and ffi-bridge connect to an IP1 Classic Server in SitaWare’s NFFI and FFI Manager (its Payload Message NFFI or FFI, and a contract for this machine’s address) and read its source layer, so SitaWare tracks reach TAK. Use a layer of real force tracks as the source layer: tracks that this pod sent to SitaWare (marked with this pod’s own system and subsystem TAK, or carrying a TAK id this pod published) are dropped when they come back; a partner pod’s tracks are kept. FFI is the newer format and the default to use.', fields: [
    { key: 'FFI_HOST', label: 'FFI: SitaWare machine to read from', placeholder: '10.0.0.5', help: 'The SitaWare machine whose IP1 Classic Server is set to the FFI payload. The server only answers a host that has a contract.' },
    { key: 'FFI_PORT', label: 'FFI: the server’s port', placeholder: '8095' },
    { key: 'NFFI_HOST', label: 'NFFI: SitaWare machine to read from', placeholder: '10.0.0.5', help: 'The same for a server set to the NFFI payload.' },
    { key: 'NFFI_PORT', label: 'NFFI: the server’s port', placeholder: '8096' },
    { key: 'FFI_SOURCE_ID', label: 'FFI: source id in the raw topic', placeholder: 'blank = server host name' },
    { key: 'NFFI_SOURCE_ID', label: 'NFFI: source id in the raw topic', placeholder: 'blank = server host name' },
    { key: 'FFI_RECONNECT_S', label: 'FFI: seconds between connection attempts', placeholder: '10' },
    { key: 'NFFI_RECONNECT_S', label: 'NFFI: seconds between connection attempts', placeholder: '10' },
  ] },
  { title: 'SitaWare HQ', icon: ShieldCheck, description: 'NVG 2.0.2 feed SitaWare polls (sitaware_layer) and NVG export URLs EFDI reads (sitaware-nvg-bridge). Feed ports, credentials and URLs are below as lists. These fields are shared defaults every listed feed inherits.', fields: [
    { key: 'SITAWARE_URL', label: 'HQ address (topology map)', placeholder: 'https://sw.example.org', help: 'Only names SitaWare on the topology map; nothing connects to it.' },
    { key: 'SITAWARE_HQ_NVG_ENABLE', label: 'NVG feed enabled (1/0)', placeholder: '1' },
    { key: 'SITAWARE_HQ_NVG_BIND', label: 'NVG feed bind address', placeholder: '0.0.0.0', help: 'A bare IP, never a URL; port and path are separate fields.' },
    { key: 'SITAWARE_HQ_NVG_PORT', label: 'NVG feed port', placeholder: '8088' },
    { key: 'SITAWARE_HQ_NVG_PATH', label: 'NVG feed path', placeholder: '/nvg' },
    { key: 'SITAWARE_HQ_NVG_USER', label: 'NVG feed username', help: 'The login SitaWare uses in its NVG Import Subscription.' },
    { key: 'SITAWARE_HQ_NVG_PASS', label: 'NVG feed password', secret: true },
    { key: 'SITAWARE_HQ_NVG_TLS_CERT', label: 'NVG feed TLS certificate path', placeholder: '/path/to/server-cert.pem' },
    { key: 'SITAWARE_HQ_NVG_TLS_KEY', label: 'NVG feed TLS key path', placeholder: '/path/to/server-key.pem', secret: true },
    { key: 'SITAWARE_HQ_NVG_STALE_S', label: 'NVG feed staleness threshold (seconds)', placeholder: '120' },
    { key: 'SITAWARE_HQ_NVG_MAX_TRACKS', label: 'NVG feed max tracked entities', placeholder: '10000' },
    { key: 'SITAWARE_HQ_NVG_ALLOW_ANONYMOUS', label: 'NVG feed allow anonymous access (1/0)', placeholder: '0' },
    { key: 'SITAWARE_HQ_NVG_ALLOW_INSECURE_HTTP', label: 'NVG feed allow plain HTTP — isolated lab only (1/0)', placeholder: '0' },
  ] },
  { title: 'Certificates and PKI', icon: KeyRound, description: 'Where this pod finds its certificate authority material: the step-ca address, the router CA that signs router certificates, and the policy signer that signs the edge policy. Paths on this host; the keys are write-only.', fields: [
    { key: 'EFDI_STEP_CA_URL', label: 'step-ca URL', placeholder: 'https://ca1.example.org:9000', help: 'The CA that issues this pod’s own certificate (WebUI Certificates page).' },
    { key: 'EFDI_ROUTER_CA_CERT_PATH', label: 'Router CA certificate path', placeholder: '${POD_STATE_DIR}/pki/router-ca-cert.pem' },
    { key: 'EFDI_ROUTER_CA_CHAIN_PATH', label: 'Router CA chain path', placeholder: '${POD_STATE_DIR}/pki/router-ca-chain.pem' },
    { key: 'EFDI_ROUTER_CA_KEY_PATH', label: 'Router CA key path', secret: true },
    { key: 'EFDI_POLICY_SIGNER_CERT_PATH', label: 'Policy signer certificate path', placeholder: '${POD_STATE_DIR}/pki/policy-signer-cert.pem', help: 'The signer lives 30 days: renew it with scripts/pki/init-policy-signer.sh before it expires.' },
    { key: 'EFDI_POLICY_SIGNER_KEY_PATH', label: 'Policy signer key path', secret: true },
  ] },
  { title: 'Video and metadata ingest', icon: Video, description: 'SRT/KLV sources and source naming for the STANAG 4609 bridge.', fields: [
    { key: 'STANAG4609_SRT_URL', label: 'STANAG 4609 SRT URL', placeholder: 'srt://host:port?mode=listener' },
    { key: 'STANAG4609_SOURCE', label: 'STANAG 4609 source label', placeholder: 'stanag_4609' },
  ] },
  { title: 'MQTT sensor feeds', icon: Wifi, description: 'MQTT broker ingress. The MQTT bridge forwards payloads verbatim; the mqtt translator reads JSON only.', fields: [
    { key: 'MQTT_HOST', label: 'MQTT broker host', placeholder: 'broker.example' },
    { key: 'MQTT_PORT', label: 'MQTT broker port', placeholder: '1883' },
    { key: 'MQTT_TOPIC', label: 'MQTT subscription filters', placeholder: 'sensors/#' },
    { key: 'MQTT_USER', label: 'MQTT username' },
    { key: 'MQTT_PASS', label: 'MQTT password', secret: true },
    { key: 'MQTT_TLS', label: 'MQTT TLS enabled (1/0)', placeholder: '0' },
  ] },
  { title: 'Sensors and data sources', icon: Radar, description: 'Common partner endpoints. Protocol-specific CAT and raw-port settings are available under Advanced.', fields: [
    { key: 'ASTERIX_ZENOH_UPSTREAM_ENDPOINT', label: 'ASTERIX upstream Zenoh endpoint', placeholder: 'tcp/zenoh2.example:7448' },
    { key: 'ASTERIX_ZENOH_UPSTREAM_ROOT', list: 'items', listPlaceholder: ['topic root', ''], label: 'ASTERIX upstream topic roots', placeholder: 'partner/org', help: 'Comma-separated. Other routers or pods whose ASTERIX you want here. The Edge routers of the Router settings page are read without it.' },
    { key: 'RELAY_KEYS', list: 'pairs', listPlaceholder: ['peer name', 'key expression'], label: 'Relay: peer keys to take from the fabric', placeholder: 'pl=pl/replay/warta/asterix-raw/v1', help: 'Leave EMPTY: automatic, every key that is not ours is a peer named by its first segment. Optional comma-separated name=key entries narrow it to chosen feeds. A peer publishes under its own key on a swarm router and the upstream link delivers it here; the relay copies every kind of data unchanged to the peer\'s own root peer-<name>, where the ordinary service for it reads it (ASTERIX decoders, NFFI/FFI/CAP/SAPIENT/STANAG routes, CoT to TAK, NVG to SitaWare, JSON); what nobody can read yet is kept as raw/other and counted (Live traffic, Peer feeds). Our own root, admin keys and our edge routers\' roots are never relayed. The upstream router must be in Trusted peers.' },
    { key: 'RELAY_ALIASES', list: 'pairs', listPlaceholder: ['first key segment, e.g. from', 'name, e.g. xx-demo'], label: 'Relay: readable names for peers', placeholder: '0f1e2d3c4b5a69788796a5b4c3d2e1f0=partner-a', help: 'Comma-separated first-key-segment=name. The name is what TAK and SitaWare show (peer-<name>), instead of an opaque prefix.' },
    { key: 'RELAY_MAX_PEERS', label: 'Relay: most peers', placeholder: '64', help: 'A peer over the limit is not relayed; it is logged once and shown under Peer feeds.' },
    { key: 'RELAY_SKIP', list: 'items', listPlaceholder: ['topic root', ''], label: 'Relay: extra roots never relayed', placeholder: 'XX/UNIT/SITE-A-EDGE', help: 'Comma-separated topic roots to leave out, on top of the edge roots this pod already reads.' },
    { key: 'ASTERIX_CATEGORIES', label: 'ASTERIX dispatch categories', placeholder: '34,48', help: 'ASTERIX categories to route off the dump port, e.g. 10,20,21,34,48,62. Blank = all.' },
    { key: 'EDGE_RAW_ROOTS', list: 'items', listPlaceholder: ['topic root', ''], label: 'Edge routers to relay raw CoT/NVG from', placeholder: 'XX/UNIT/SITE-A-EDGE', help: 'Comma-separated topic roots of EFDI-Edge routers. CoT they relay raw goes to TAK (tak_layer) and NVG into the SitaWare feed (sitaware_layer), after checks. Empty = off.' },
    { key: 'EDGE_RAW_RATE_PER_S', label: 'Raw datagrams accepted per second per edge router', placeholder: '200' },
    { key: 'CAT10_PORT', label: 'CAT-010 port', placeholder: '50010', help: 'Only needed if this category has its own dedicated port instead of using the shared ingress port above.' }, { key: 'CAT21_PORT', label: 'CAT-021 port', placeholder: '50021' },
    { key: 'CAT34_RADAR_PASSIVE', label: 'CAT-034 radar is passive (1)', placeholder: '', help: 'Set 1 only if the radar is a passive coherent location system.', secret: false },
    { key: 'CAT34_PORT', label: 'CAT-034 port', placeholder: '50034' }, { key: 'CAT48_PORT', label: 'CAT-048 port', placeholder: '50048' },
    { key: 'CAT62_PORT', label: 'CAT-062 port', placeholder: '50062' },
  ] },
]

// Owned by the Router settings page: never edited, and never listed under "Additional deployment settings" (api/control.py CONFIG_PAGE_KEYS).
export const CONFIG_OWNED_KEYS = new Set(['PARTNER_NAMESPACE', 'NAMESPACE_PREFIX', 'DATA_NAMESPACE_PREFIX', 'ZENOH_LOCAL_ENDPOINT'])
export const KNOWN_KEYS = new Set(FIELD_GROUPS.flatMap(group => group.fields.map(field => field.key)))

// Cards that hold several kinds of field get subheadings; fields are shown grouped by them, in this order.
const SECTION_ORDER: Record<string, string[]> = {
  'TAK and CoT': ['Connection to the TAK Server', 'Client certificate files', 'Ingest (TAK users into the fabric)'],
  'SitaWare HQ': ['NVG feed (EFDI to SitaWare)', 'Topology map'],
  'Sensors and data sources': ['Relay from other Zenoh routers', 'UDP dump port', 'ASTERIX categories and ports'],
}

export function sectionOf(group: string, key: string): string | undefined {
  if (group === 'TAK and CoT') {
    if (key.startsWith('TAK_INGEST_')) return 'Ingest (TAK users into the fabric)'
    return /^TAK_(CA|CERT|KEY)$/.test(key) ? 'Client certificate files' : 'Connection to the TAK Server'
  }
  if (group === 'SitaWare HQ') {
    return key.startsWith('SITAWARE_HQ_NVG_') ? 'NVG feed (EFDI to SitaWare)' : 'Topology map'
  }
  if (group === 'Sensors and data sources') {
    if (key.startsWith('ASTERIX_ZENOH_') || key.startsWith('EDGE_RAW_')) return 'Relay from other Zenoh routers'
    return 'ASTERIX categories and ports'
  }
  return undefined
}

export function sortBySection(group: FieldGroup): Field[] {
  const order = SECTION_ORDER[group.title]
  if (!order) return group.fields
  const rank = (f: Field) => { const i = order.indexOf(sectionOf(group.title, f.key) ?? ''); return i < 0 ? order.length : i }
  return group.fields.map((f, i) => ({ f, i })).sort((a, b) => rank(a.f) - rank(b.f) || a.i - b.i).map(x => x.f)
}

export function groupConfiguredCount(group: FieldGroup, values: Record<string, string>, secrets: Record<string, boolean>): number {
  return group.fields.filter(f => (values[f.key]?.trim() ? true : false) || secrets[f.key]).length
}

