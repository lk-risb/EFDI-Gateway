import test from 'node:test'
import assert from 'node:assert/strict'
import { attention, type AttentionInput } from './attention.ts'

const NOW = 1_700_000_000
const base: AttentionInput = { role: 'superadmin', now: NOW, failures: [] }
const texts = (input: Partial<AttentionInput>) => attention({ ...base, ...input }).map(i => i.text).join(' | ')

test('healthy data gives no line', () => {
  assert.deepEqual(attention({
    ...base,
    services: [{ name: 'zenoh-router', status: 'running', health: 'healthy' }, { name: 'zenoh-admin-db', status: 'running', health: 'none' }],
    runtime: { services: [{ name: 'tak_layer', running: true, status: 'running' }, { name: 'cot-in', running: false, status: 'stopped' }], selected_services: ['tak_layer'] },
    certs: [{ name: 'pod-cert', days_remaining: 200, warn_days: 30 }], signerDays: 25,
    pending: { waiting: [], stale: [], stale_edge_days: 14 }, routers: [{ target: 'a-edge', state: 'ok' }],
    vulns: { available: true, error: null, targets: [{ critical: 0, high: 0 }] }, missed: {},
  }), [])
})

test('an unhealthy running container is a fault', () => {
  const items = attention({ ...base, services: [{ name: 'zenoh-router', status: 'running', health: 'unhealthy' }] })
  assert.equal(items.length, 1)
  assert.equal(items[0].level, 'bad')
  assert.match(items[0].text, /zenoh-router is unhealthy/)
})

test('a stopped container and a stopped selected service are faults; an unselected one is not', () => {
  assert.match(texts({ services: [{ name: 'zenoh-admin-db', status: 'exited', health: 'none' }] }), /zenoh-admin-db is not running/)
  const runtime = { services: [{ name: 'tak_layer', running: false, status: 'crashed' }, { name: 'cot-in', running: false, status: 'stopped' }], selected_services: ['tak_layer'] }
  assert.match(texts({ runtime }), /tak_layer crashed/)
  assert.doesNotMatch(texts({ runtime }), /cot-in/)
})

test('all containers unknown means the control agent, not three stopped services', () => {
  const services = ['zenoh-router', 'zenoh-admin', 'zenoh-admin-db'].map(name => ({ name, status: 'not_found', health: 'none' }))
  const items = attention({ ...base, services })
  assert.equal(items.length, 1)
  assert.match(items[0].text, /Cannot read service states/)
})

test('waiting and silent edge routers, each silent one named once', () => {
  const t = texts({
    pending: { waiting: [{}, {}], stale: ['xx/unit/b-edge'], stale_edge_days: 14 },
    routers: [{ target: 'xx/unit/b-edge', state: 'silent' }, { target: 'xx/unit/c-edge', state: 'silent' }],
  })
  assert.match(t, /2 edge routers wait for approval/)
  assert.match(t, /2 edge routers are silent: b-edge, c-edge/)
})

test('signer and certificate days', () => {
  assert.match(texts({ signerDays: 6 }), /policy signer expires in 6 days/)
  assert.match(texts({ signerDays: 0 }), /policy signer has expired/)
  assert.equal(texts({ signerDays: 10 }), '')
  assert.match(texts({ certs: [{ name: 'pod-cert', days_remaining: 1, warn_days: 30 }] }), /pod-cert expires in 1 day\b/)
  assert.match(texts({ certs: [{ name: 'pod-cert', days_remaining: -2, warn_days: 30 }] }), /pod-cert has expired/)
})

test('a certificate that lives 30 days and renews itself is no warning on its first day', () => {
  assert.equal(texts({ certs: [{ name: 'pod-cert', days_remaining: 29, warn_days: 7 }] }), '')
  assert.match(texts({ certs: [{ name: 'pod-cert', days_remaining: 6, warn_days: 7 }] }), /pod-cert expires in 6 days/)
  assert.match(texts({ certs: [{ name: 'pod-cert', days_remaining: 29, warn_days: 30 }] }), /pod-cert expires in 29 days/)
})

test('services without a setting are one line', () => {
  const service = (name: string) => ({ name, running: false, status: 'needs-config' })
  const items = attention({ ...base, runtime: { selected_services: ['a', 'b'], services: [service('a'), service('b'), service('not-selected')] } })
  assert.deepEqual(items.map(i => i.text), ['2 services need a setting: a, b.'])
})

test('vulnerabilities and lost samples', () => {
  assert.match(texts({ vulns: { available: true, error: null, targets: [{ critical: 1, high: 2 }, { critical: 2, high: 0 }] } }), /3 critical and 2 high/)
  assert.match(texts({ missed: { tracks: { samples_missed: 5, last: NOW - 60 } } }), /5 lost samples.*tracks/)
  assert.equal(texts({ missed: { tracks: { samples_missed: 5, last: NOW - 2 * 86400 } } }), '')
})

test('a failed load is itself a line', () => {
  const items = attention({ ...base, failures: [{ what: 'service states', since: null }, { what: 'router topology', since: NOW - 120 }] })
  assert.match(items[0].text, /Could not load service states/)
  assert.match(items[1].text, /router topology.*not updated since/i)
})

test('every line links to a page the role may open', () => {
  const items = attention({ ...base, role: 'readonly', signerDays: 1, missed: { t: { samples_missed: 1, last: NOW } } })
  assert.equal(items.length, 2)
  for (const item of items) assert.ok(['#vulnerabilities', '#services', '#details', '/topology', '/'].includes(item.to), item.to)
})

test('a disconnected router is bad, unreadable router data and a filling disk are warnings', () => {
  const base = { role: 'superadmin', now: 1000, failures: [] }
  assert.deepEqual(attention({ ...base, status: { connected: false, admin_space_reachable: false } }).map(i => [i.level, i.to]), [['bad', '#details']])
  assert.match(attention({ ...base, status: { connected: true, admin_space_reachable: false } })[0].text, /router/i)
  assert.equal(attention({ ...base, status: { connected: true, admin_space_reachable: true }, disk: 40 }).length, 0)
  assert.equal(attention({ ...base, disk: 86 })[0].level, 'warn')
  assert.equal(attention({ ...base, disk: 96 })[0].level, 'bad')
})
