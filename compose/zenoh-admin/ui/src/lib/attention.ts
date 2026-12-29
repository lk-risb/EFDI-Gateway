// What the operator must look at first. Pure: the Dashboard hands in whatever it could load; a part it has not loaded yet is left out here,
// and a part it could not load is in `failures`.
import { canOpen } from './nav.ts'
import { countText } from './count.ts'

export interface Failure { what: string; since: number | null }   // since: unix seconds of the last good answer, null if there never was one
export interface CertLeft { name: string; days_remaining: number; warn_days: number }
export interface AttentionInput {
  role: string
  now: number                 // unix seconds
  failures: Failure[]
  services?: { name: string; status: string; health: string }[]
  runtime?: { services: { name: string; running: boolean; status: string }[]; selected_services: string[] }
  certs?: CertLeft[]
  signerDays?: number | null
  pending?: { waiting: unknown[]; stale: string[]; stale_edge_days: number }
  routers?: { target: string; state: string }[]
  vulns?: { available: boolean; error: string | null; targets: { critical: number; high: number }[] }
  missed?: Record<string, { samples_missed: number; last?: number }>
  status?: { connected: boolean; admin_space_reachable: boolean }
  disk?: number               // percent used
}
export interface Item { level: 'bad' | 'warn'; text: string; to: string }

const RECENT_S = 86400
const hhmm = (seconds: number) => new Date(seconds * 1000).toLocaleTimeString([], { hour: '2-digit', minute: '2-digit' })
const days = (n: number) => countText(Math.ceil(n), 'days')
const names = (list: string[]) => list.slice(0, 5).join(', ') + (list.length > 5 ? ` and ${list.length - 5} more` : '')

export function certState(cert: CertLeft): 'ok' | 'warn' | 'critical' {
  if (cert.days_remaining > cert.warn_days) return 'ok'
  return cert.days_remaining > Math.min(7, cert.warn_days / 2) ? 'warn' : 'critical'
}

export function attention(input: AttentionInput): Item[] {
  const items: Item[] = []
  // A page the role cannot open is no use as a link.
  const add = (level: Item['level'], text: string, to: string, fallback = '#services') =>
    items.push({ level, text, to: to.startsWith('#') || canOpen(to, input.role) ? to : fallback })

  for (const f of input.failures) {
    add('bad', f.since === null ? `Could not load ${f.what}. These checks are not done.` : `${f.what[0].toUpperCase()}${f.what.slice(1)} not updated since ${hhmm(f.since)}.`, '#details')
  }

  if (input.status && !input.status.connected) add('bad', 'The console is not connected to the Zenoh router. Check the router container.', '#details')
  else if (input.status && !input.status.admin_space_reachable) add('warn', 'The router does not answer admin requests. Check the router container.', '#details')
  const disk = input.disk ?? 0
  if (disk >= 85) add(disk >= 95 ? 'bad' : 'warn', `The disk is ${Math.round(disk)}% full. Free space on the gateway.`, '#details')

  const containers = input.services ?? []
  if (containers.length > 0 && containers.every(s => s.status === 'not_found')) {
    add('bad', 'Cannot read service states. Check that the host control agent runs.', '#services')
  } else {
    for (const s of containers) {
      if (s.status !== 'running') add('bad', `${s.name} is not running (${s.status.replace(/_/g, ' ')}).`, '#services')
      else if (s.health === 'unhealthy') add('bad', `${s.name} is unhealthy.`, '#services')
      else if (s.health === 'starting') add('warn', `${s.name} is still starting.`, '#services')
    }
  }

  const unset: string[] = []
  const selected = new Set(input.runtime?.selected_services ?? [])
  for (const s of input.runtime?.services ?? []) {
    if (!selected.has(s.name)) continue
    if (s.status === 'crashed') add('bad', `Service ${s.name} crashed.`, '/runtime')
    else if (s.status === 'needs-config') unset.push(s.name)
    else if (s.status === 'auth-failed') add('warn', `Service ${s.name}: the headquarters sign-in fails.`, '/runtime')
    else if (s.status === 'client-stale') add('warn', `Service ${s.name}: headquarters stopped reading it.`, '/runtime')
    else if (!s.running) add('bad', `Service ${s.name} is stopped.`, '/runtime')
  }

  if (unset.length > 0) add('warn', `${countText(unset.length, 'services')} ${unset.length === 1 ? 'needs' : 'need'} a setting: ${names(unset)}.`, '/runtime')

  const signer = input.signerDays
  if (signer !== undefined && signer !== null && signer < 10) {
    add(signer <= 0 ? 'bad' : 'warn', signer <= 0 ? 'The policy signer has expired. Nothing is signed until you renew it on the CA host.'
      : `The policy signer expires in ${days(signer)}. Renew it on the CA host.`, '/certificates', '/')
  }
  for (const c of input.certs ?? []) {
    if (c.days_remaining < 0) add('bad', `Certificate ${c.name} has expired. Issue a new one.`, '/certificates', '/')
    else if (certState(c) !== 'ok') add(certState(c) === 'critical' ? 'bad' : 'warn', `Certificate ${c.name} expires in ${days(c.days_remaining)}.`, '/certificates', '/')
  }

  const waiting = input.pending?.waiting.length ?? 0
  if (waiting > 0) add('warn', `${countText(waiting, 'edge routers')} ${waiting === 1 ? 'waits' : 'wait'} for approval.`, '/edge-routers', '/topology')
  const short = (root: string) => root.slice(root.lastIndexOf('/') + 1)
  const silent = [...new Set([...(input.pending?.stale ?? []), ...(input.routers ?? []).filter(r => r.state === 'silent').map(r => r.target)].map(short))]
  if (silent.length > 0) add('warn', `${countText(silent.length, 'edge routers')} ${silent.length === 1 ? 'is' : 'are'} silent: ${names(silent)}.`, '/edge-routers', '/topology')

  const critical = input.vulns?.targets.reduce((n, t) => n + t.critical, 0) ?? 0
  const high = input.vulns?.targets.reduce((n, t) => n + t.high, 0) ?? 0
  if (critical + high > 0) add(critical ? 'bad' : 'warn', `${critical} critical and ${high} high vulnerabilities. Update the affected images.`, '#vulnerabilities')
  if (input.vulns?.available && input.vulns.error) add('warn', 'The last vulnerability scan failed. Scan again.', '#vulnerabilities')

  const lost = Object.entries(input.missed ?? {}).filter(([, m]) => m.samples_missed > 0 && input.now - (m.last ?? 0) < RECENT_S)
  if (lost.length > 0) {
    const total = lost.reduce((n, [, m]) => n + m.samples_missed, 0)
    add('warn', `${countText(total, 'lost samples')} in feeds that lost data in the last 24 hours: ${names(lost.map(([k]) => k))}.`, input.role === 'readonly' ? '#details' : '/flow')
  }
  return items.sort((a, b) => Number(a.level !== 'bad') - Number(b.level !== 'bad'))
}
