// One table of pages. The sidebar, the page heading, the browser tab and the links between pages all read it, so they use the same words.
export type Mode = 'efdi' | 'cluster'
export interface Page { to: string; label: string; need?: 'admin' | 'superadmin'; local?: boolean }

const P = (to: string, label: string, need?: Page['need'], local?: boolean): Page => ({ to, label, need, local })

const OVERVIEW = [P('/', 'Dashboard'), P('/topology', 'Topology'), P('/flow', 'Live traffic'),
  P('/terminal', 'Terminal'), P('/apps', 'Applications')]
const OPERATE = [P('/gateways', 'Gateways', 'admin'), P('/edge-routers', 'Edge routers', 'admin'), P('/router-settings', 'Router settings', 'admin'), P('/runtime', 'Runtime Control', 'admin')]
const ADMINISTRATION = [P('/admin-users', 'Admin Users', 'superadmin'), P('/certificates', 'Certificates', 'superadmin'),
  P('/publish-builder', 'Publish Script', 'superadmin'), P('/changes', 'Changes', 'admin'), P('/logs', 'Logs', 'admin'),
  P('/shell', 'Shell', 'superadmin', true), P('/audit-log', 'Audit Logs', 'superadmin')]
const CLUSTER = [P('/apps', 'Applications'), P('/cluster', 'Cluster')]
const OTHER = [P('/ui-settings', 'WebUI settings', 'admin'), P('/login', 'Sign in')]

const ALL = [...OVERVIEW, ...OPERATE, ...ADMINISTRATION, ...CLUSTER, ...OTHER]
const RANK: Record<string, number> = { readonly: 0, admin: 1, superadmin: 2 }

export const pageTitle = (path: string): string => ALL.find(p => p.to === path)?.label ?? ''

export function canOpen(path: string, role: string | null, authProvider?: string | null): boolean {
  const page = ALL.find(p => p.to === path)
  if (!page) return true
  if (page.local && authProvider && authProvider !== 'local') return false
  return (RANK[role ?? ''] ?? 0) >= (page.need ? RANK[page.need] : 0)
}

export function sidebar(mode: Mode, role: string | null, authProvider?: string | null): { label: string; entries: Page[] }[] {
  const groups = mode === 'cluster' ? [{ label: 'Cluster', entries: CLUSTER }] : [
    { label: 'Overview', entries: OVERVIEW },
    { label: 'Operate', entries: OPERATE },
    { label: 'Administration', entries: role === 'superadmin' ? ADMINISTRATION : [] },
  ]
  return groups.map(g => ({ ...g, entries: g.entries.filter(p => canOpen(p.to, role, authProvider)) })).filter(g => g.entries.length > 0)
}

/** The sidebar follows the page; Applications is in both and keeps the current one. */
export function modeFor(path: string, current: Mode): Mode {
  if (path === '/apps') return current
  return path === '/cluster' ? 'cluster' : 'efdi'
}
