import type { Answer } from './stub'

export const CONFIG_FIELDS = {
  mtls_port: 7447, local_tcp_port: 7448, fabric_endpoint: 'tls/router-a.example.org:7447', partner_namespace: 'gateway1',
  inbound_namespace: 'in/gateway1', namespace_prefix: 'xx/org/unit', publish_prefix: 'xx/org/unit', verify_name_on_connect: true,
  plugins_loading_enabled: true, fabric_endpoints: ['tls/router-a.example.org:7447', 'tls/router-b.example.org:7447'],
  swarm_endpoints: ['tls/192.0.2.10:7447'], fabric_tls_profile: 'efdi', enable_quic: false, quic_port: 7449, mqtt_enabled: false,
  mqtt_bind: '127.0.0.1:1883', link_lease_ms: 0, link_keep_alive: 0, edge_routers: ['xx/org/unit/site-a-edge', 'xx/org/unit/site-b-edge'],
  trusted_peers: ['router-a', 'router-b'], partners: ['peer-xx: air/**, land/**'], upstream_limits: ['router-a: out=raw/**'],
  share_keys: ['from/xx/org/unit/**'], gateway_peers: ['gateway2: tls/198.51.100.100:7447'],
}

export const configPage: Record<string, Answer> = {
  'GET /api/config': {
    bootstrap: false, fields: CONFIG_FIELDS, path: '/zenoh-config/config.json5', fabric_presets: [],
    tls_profiles: { efdi: 'EFDI' }, plaintext_tls_profiles: [], loaded_version: 'v1',
  },
  'GET /api/config/partners/agreement': { digest: 'abc123', ca_fingerprints: ['AA:BB:CC'] },
  'GET /api/status': { fabric_endpoints: [{ endpoint: 'tls/router-a.example.org:7447', state: 'connected', detail: 'link up' }] },
  'GET /api/config/exceptions': { rows: [
    { kind: 'partner', name: 'peer-xx', what: 'air/**, land/**', reason: '', until: '', by: '', state: 'missing' },
    { kind: 'release', name: 'ingest:json:xx', what: 'tak', reason: 'exercise', until: '2027-01-01', by: 'operator', state: 'ok' },
  ] },
  'GET /api/release-rules': { rules: [{ source: 'ingest:json:xx', affiliation: '', to: ['tak'] }], c2_systems: ['tak', 'sitaware', 'partner'], loaded_version: 'v1' },
  'GET /api/radar-sites': { sensors: [{ sac: 1, sic: 2, show_on_c2: false }] },
  'GET /api/radar-sites/sources': { sources: [] },
  'POST /api/config/validate': {
    valid: true, detail: 'Zenoh accepted the candidate configuration', warnings: ['Partner peer-xx has no reason recorded.'],
    upstream_effects: ['router-a: out=raw/** stops 3 keys'], changes: { widening: ['edge router site-c-edge may send data'], narrowing: [] },
  },
  'PUT /api/config': { status: 'applied', restarted: true, warnings: [], upstream_effects: [], changes: { widening: [], narrowing: [] }, loaded_version: 'v2', replaced_version: 'v1' },
  'GET /api/config/rendered': { rendered: '{\n  connect: { endpoints: [], },\n}', loaded_version: 'v1' },
  'PUT /api/config/rendered': { restarted: true, status: 'applied' },
  'GET /api/topology': { nodes: [], transport_edges: [] },
  'GET /api/runtime': { services: [{ name: 'zenoh', running: false, status: 'stopped', pid: null }, { name: 'tak_layer', running: true, status: 'running', pid: 4 }], selected_services: [], config: {}, editable_keys: [], env_file: '.env', control_port: 8790 },
  'POST /api/runtime/services/zenoh/start': { ok: true },
}

export const healthy: Record<string, Answer> = {
  'GET /api/status': {
    connected: true, router_zid: '5f0c8a1b2d3e4f5061728394a5b6c7d8', endpoint: 'tcp/127.0.0.1:7448', admin_space_reachable: true,
    subscriber_count: 2, subscribers: ['xx/org/unit/air/**', '@/**'], queryable_count: 1, queryables: ['@/router'], storages: [], peer_count: 1,
    peers: [{ zid: 'aa11bb22cc33', whatami: 'router', link_count: 1 }],
  },
  'GET /api/health': {
    services: [{ name: 'zenoh-router', status: 'running', health: 'healthy' }, { name: 'zenoh-admin', status: 'running', health: 'healthy' }, { name: 'zenoh-admin-db', status: 'running', health: 'none' }],
    system: { cpu_percent: 12, mem_used_mb: 2100, mem_total_mb: 8000, disk_used_gb: 40, disk_total_gb: 120, uptime_seconds: 90000, load_avg: [0.2, 0.3, 0.4], net_rx_bytes_per_sec: 2200000, net_tx_bytes_per_sec: 340000, certs: [{ name: 'pod-cert', expires_at: '2027-06-01', days_remaining: 160 }] },
  },
  'GET /api/runtime': { services: [{ name: 'tak_layer', running: true, status: 'running', pid: 10 }], selected_services: ['tak_layer'], config: {}, editable_keys: [], env_file: '', control_port: 0 },
  'GET /api/topology': { nodes: [{ namespace: 'xx/org/unit/gateway1', router_zid: '5f0c8a1b', parent_namespace: null, role: 'pod', layer: 'gateway', children: [], healthy: true, online: true, last_seen_seconds: 1, neighbors: [], config_status: null, config_status_version: null, config_status_at: null, config_fields: null }], transport_edges: [] },
  'GET /api/data-stats': { missed: {}, samples_missed_total: 0, ingress: { 'cat48': { bytes_in: 1000, bytes_out: 0, frames_in: 4, frames_out: 0, since: 0 } }, egress: {}, ingress_bytes_total: 1000, ingress_frames_total: 4, egress_bytes_total: 0, egress_frames_total: 0 },
  'GET /api/data-volume': { days: 7, series: [], totals_gb: {}, avg_per_day_gb: {}, covered_hours: 0, peak_hour: null, latest_hour: null, feeds: [] },
  'GET /api/vulns': { available: true, running: false, scanned_at: 1760000000, trivy: '0.1', error: null, targets: [{ kind: 'image', name: 'zenoh-admin', critical: 0, high: 0, error: null }], findings: [] },
  'GET /api/pki/status': { policy_signer: { days_left: 25 } },
  'GET /api/fleet/pending': { waiting: [], stale: [], stale_edge_days: 14, prefix: 'xx/org/unit' },
  'GET /api/fleet/routers': { declared: null, poll_every_s: 300, mock: false, routers: [] },
}

export const users = [
  { id: 'u1', username: 'operator', role: 'superadmin', is_active: true, created_at: '2026-01-01T00:00:00Z' },
  { id: 'u2', username: 'second', role: 'admin', is_active: true, created_at: '2026-01-02T00:00:00Z' },
]
export const otherPages: Record<string, Answer> = {
  'GET /api/admin-users': { users },
  'PATCH /api/admin-users/u2': {},
  'GET /api/app-links': { links: [{ id: 1, name: 'Proxmox', url: 'https://proxmox.example.org', description: 'Virtual machines', group: 'Infrastructure', icon: 'Server' }] },
  'GET /api/app-links/status': { status: {} },
  'GET /api/config-revisions': [],
  'GET /api/runtime': { services: [], selected_services: [], config: {}, editable_keys: [], env_file: '.env', control_port: 1 },
  'GET /api/runtime/catalog': { services: [] },
  'GET /api/fleet/jobs': { jobs: [{ id: 'j1', action: 'status', status: 'running', created_at: '2026-01-01T00:00:00Z', counts: { ok: 1 }, note: '' }] },
  'POST /api/fleet/jobs/j1/stop': {},
}

const profile = { id: 'efdi', label: 'EFDI', requires_client_cn: true, cert_subdir: 'efdi', client_cert_filename: 'client-cert.pem', client_key_filename: 'client-key.pem', root_ca_filename: 'root-ca.pem', router_connect_certificate: 'pod-cert.pem', router_connect_private_key: 'pod-key.pem', router_root_ca: 'root.pem' }
export const publishPage: Record<string, Answer> = {
  'GET /api/publish-script/defaults': { current_endpoint: 'tls/router-a.example.org:7447', client_cn: 'gateway1', cert_dir: '/certs', tls_profile: 'efdi', verify_name_on_connect: true, config_path: '/zenoh-config/config.json5', publish_root: 'xx/org/unit/gateway1', profile, profiles: [profile] },
  'GET /api/runtime': { services: [{ name: 'zenoh-router', running: true, status: 'running', pid: 3 }], selected_services: [], config: {}, editable_keys: [], env_file: '.env', control_port: 8790 },
  'GET /api/topology': { nodes: [], transport_edges: [] },
  'GET /api/config': { bootstrap: false, fields: { partner_namespace: 'gateway1' } },
  'GET /api/config/rendered': { rendered: '{\n  connect: { endpoints: [] },\n}' },
}

const job = { id: 'j1', action: 'status', status: 'done', created_at: '2026-01-01T00:00:00Z', counts: { ok: 1 }, note: '' }
export const fleetPage: Record<string, Answer> = {
  'GET /api/fleet/pending': { waiting: [{ name: 'site-c-edge', address: '192.0.2.7', via: 'intent', first_seen: '2026-01-01T00:00:00Z', last_seen: '2026-01-02T00:00:00Z' }], stale: ['xx/org/unit/site-b-edge'], stale_edge_days: 14, prefix: 'xx/org/unit' },
  'POST /api/fleet/pending/site-c-edge/approve': {},
  'POST /api/config/cut': {},
  'GET /api/fleet/routers': { declared: 'v0.1.0', poll_every_s: 300, mock: false, routers: [{ target: 'xx/org/unit/site-a-edge', state: 'ok', coverage: 'observed', sync: 'in sync', health: 'healthy', why: '', version: 'v0.1.0', declared: 'v0.1.0', age_s: 5, uptime_s: 100, services: 3, last_update: null, intent_version: 2, intent_error: null, intent_at: 1760000000, deploy_history: [] }] },
  'GET /api/fleet/registry': { routers: [{ name: 'site-a-edge', state: 'enrolled', note: '', deadline: null, state_at: null }], states: ['issued', 'enrolled', 'revoked'] },
  'PUT /api/fleet/registry/site-a-edge': {},
  'GET /api/gateway-sync/fleet': { me: 'gateway1', gateways: [{ name: 'gateway2', self: false, root: 'xx/org/unit/gateway2', reachable: true, version: 'v0.1.0', services_up: 30, services_down: 1, router: true, disk_pct: 90, cert_days: 90, signer_days: 20, sync_version: 3, feeds: ['tak'], translates: [] }], busy: [], ops: ['now', 'restart'] },
  'POST /api/gateway-sync/fleet/gateway2/action': {},
  'GET /api/gateway-sync': { me: 'gateway1', members: [{ name: 'gateway2', url: 'https://gateway2.example.org' }], version: 3, origin: 'gateway1', errors: [], last: {}, overridden: [], loaded_version: 'v1' },
  'PUT /api/gateway-sync/members': {},
  'GET /api/fleet/intent': { version: 2, settings: { EDGE_BUFFER_SAMPLES: '500' }, release: 'v0.1.0', canaries: ['xx/org/unit/site-a-edge'], wave_pct: 10, min_confirm_pct: 50, state: 'rolling', note: '', loaded_version: 'v1' },
  'PUT /api/fleet/intent': {},
  'GET /api/fleet/signers': { count: 1, signers: 'operator@example.org namespaces="git" ssh-ed25519 AAAA', loaded_version: 'v1' },
  'PUT /api/fleet/signers': { count: 1 },
  'GET /api/fleet/signers/gateway-update': { wanted: 'v0.2.0', current: 'v0.1.0', waiting: '', window: '02:00-05:00', last: {} },
  'POST /api/fleet/signers/gateway-update': { started: 'update' },
  'GET /api/backups': { dir: '/backups', archives: [{ name: 'efdi-state-1.tar.enc', bytes: 1048576, at: 1760000000 }], last_restore: {} },
  'POST /api/backups/restore': {},
  'GET /api/host/health-check': { last: { state: 'done', rc: 0, at: 1760000000 }, output: 'all good' },
  'POST /api/host/health-check': {},
  'GET /api/deploy-credentials': { configured: true, host: 'git.example.org', username: 'efdi-deploy', updated_at: null },
  'DELETE /api/deploy-credentials': {},
  'GET /api/fleet/jobs': { jobs: [job] },
  'GET /api/fleet/jobs/j1': { ...job, state: { targets: { 'xx/org/unit/site-a-edge': { state: 'ok', attempts: 1, answer: { ok: true } } }, batch_size: 5, max_fail_pct: 20 } },
  'POST /api/edge-control/send': { ok: true },
}

export const runtimePage: Record<string, Answer> = {
  'GET /api/runtime': { services: [{ name: 'tak_layer', running: true, status: 'running', pid: 10 }, { name: 'sapient', running: false, status: 'needs-config', pid: null, details: { reason: 'no input set' } }], selected_services: ['tak_layer'], config: { RELAY_KEYS: 'pl=pl/x', MQTT_PASS: { configured: true }, EXTRA_SETTING: '1' }, editable_keys: ['EXTRA_SETTING'], env_file: '.env', control_port: 8790 },
  'GET /api/runtime/catalog': { services: [{ name: 'tak_layer', group: 'C2 systems', kind: 'layer', description: 'Draws tracks on a TAK server', source: 'layers/vendors/tak/tak_layer.py' }, { name: 'sapient', group: 'Sensors', kind: 'protocol', description: 'Reads SAPIENT', source: 'protocols/sapient.py' }] },
  'GET /api/runtime/logs/tak_layer': { lines: ['ready'] },
  'GET /api/sitaware-targets/egress': [{ id: 'e1', name: 'hq', bind: '0.0.0.0', port: 8088, path: '/nvg', enabled: true, has_credentials: true, running: true }],
  'GET /api/sitaware-nvg-import': [{ id: 'n1', name: 'partner', host: 'sitaware.example.org', enabled: true, tls_verify: false, ca_file: null, shapes: false, status: { ok: true, at: 1760000000, points: 2 } }],
  'GET /api/tak-servers': [{ name: 'north', host: 'tak.example.org', port: 8089, enabled: true, tls: true, alerts: true, receive: false, has_certificate: false, status: { out: { running: true, pid: 4 } } }],
  'DELETE /api/sitaware-targets/egress/e1': {},
  'DELETE /api/sitaware-nvg-import/n1': {},
  'DELETE /api/tak-servers/north': {},
  'PUT /api/runtime/config': {},
}

const pem = { present: true, certificates: [{ subject: 'CN=gateway1', issuer: 'CN=Example CA', serial: '1234567890abcdef1234567890abcdef', not_before: '2026-01-01T00:00:00Z', not_after: '2027-01-01T00:00:00Z', days_left: 160, sans: ['gateway1.example.org'], is_ca: false, sha256: 'ab'.repeat(32) }] }
export const certPage: Record<string, Answer> = {
  'GET /api/health': healthy['GET /api/health'],
  'GET /api/pki/status': { configured: false, available: false, issuer: null, expires_at: null, path_length: null, step_ca_available: false, managed_trust: { ready: false } },
  'GET /api/pki/invitations': [{ id: 'i1', child_name: 'Branch router', namespace: 'region/branch-1', max_delegation_depth: 0, created_at: '2026-01-01T00:00:00Z', expires_at: '2026-01-02T00:00:00Z', used_at: null, status: 'expired', issued_serials: null }],
  'GET /api/certs/bootstrap/status': { bootstrap: true },
  'GET /api/config': configPage['GET /api/config'],
  'GET /api/certs/current': { settings: { partner_namespace: 'gateway1', namespace_prefix: 'xx/org/unit', step_ca_url: 'https://ca1.example.org:9000', issued_by: 'step-ca' }, router: { directory: '/zenoh-config/tls', ca_root: pem, certificate: pem, private_key: { present: true, type: 'EC', matches_certificate: true } }, client: { directory: '/certs', ca_root: pem, certificate: pem, private_key: { present: false } } },
}

export const topicsPage: Record<string, Answer> = {
  'GET /api/topics': { catalog_topic: 'xx/org/gateway1/_meta/catalog', topics: [{ id: 't1', key_expr: 'xx/org/gateway1/land/friendly/unit/tracks/v1', encoding: 'application/json', direction: 'publish', description: '' }], observed: [{ key_expr: 'xx/org/gateway1/air/unknown/tracks/v1', encoding: 'application/json', sample_count: 3, last_seen: '2026-01-01T00:00:00Z' }] },
  'DELETE /api/topics/t1': {},
  'POST /api/topics': {},
}

const flowFeed = { feed: 'xx/org/gateway1/air/friendly/aircraft', msgs_s: 2, kbit_s: 4, peak_kbit_s: 9, topics: [{ key: 'xx/org/gateway1/air/friendly/aircraft/tracks/v1', kbit_s: 4 }] }
export const flowPage: Record<string, Answer> = {
  'GET /api/flow/summary': { now: 1760000000, since: 1759990000, events_per_s_60: [1, 2], bytes_per_s_60: [1, 2], events_per_5s_300: [3], bytes_per_5s_300: [3], events_5m: 12, bytes_5m: 3000, groups: [{ group: flowFeed.feed, events: 12, bytes: 3000 }], distinct_keys_24h: 4, new_keys_last_hour: 1, keys_capped: false, edges: [{ edge: 'xx/org/site-a-edge', events: 0, bytes: 0, last_seen: null, events_per_5s_300: [0] }] },
  'GET /api/flow/events': { events: [{ seq: 1, ts: 1760000000, key: flowFeed.topics[0].key, bytes: 200, fmt: 'json', inspectable: true, registered: false }], registrations: 2 },
  'GET /api/flow/history': { hours: ['2026-01-01T00:00:00Z'], feeds: { [flowFeed.feed]: [5] } },
  'GET /api/latency': { budget_ms: 2000, window_s: 300, stages: [{ stage: 'fabric/gateway', kind: 'fabric', n: 5, p50_ms: 10, p95_ms: 20, p99_ms: 30, max_ms: 40, min_ms: 1, seen_s_ago: 1 }] },
  'GET /api/peers': { report_age_s: 2, max_peers: 64, refused: {}, peers: [{ name: 'xx-partner', samples: 3, bytes: 1000, undecoded: 1, kinds: { json: 3 }, seen_s_ago: 4 }] },
  'GET /api/flow/bandwidth': { window_s: 60, feeds: [flowFeed], total: { msgs_s: 2, kbit_s: 4, peak_kbit_s: 9 } },
  'GET /api/flow/requirements': { hours: 24, feeds: [{ feed: flowFeed.feed, msgs_s: 2, avg_kbit_s: 3, busiest_hour_kbit_s: 4, peak_kbit_s: 9, gb_per_day: 0.1 }], total: { avg_kbit_s: 3, busiest_hour_kbit_s: 4, sum_of_peaks_kbit_s: 9, gb_per_day: 0.1 } },
}
