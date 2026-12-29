import { LoadView } from '@/components/ui/load-view'
import { useLoad } from '@/hooks/useLoad'
import { Button } from '@/components/ui/button'
import { ConfirmDialog, Dialog } from '@/components/ui/dialog'
import { createFileRoute, redirect } from '@tanstack/react-router'
import { useState } from 'react'
import { Layout } from '@/components/Layout'
import { PageHeader } from '@/components/PageHeader'
import { apiFetch, apiJson, errorDetail } from '@/lib/api'
import { notify } from '@/lib/notify'
import { useAuth } from '@/store/auth'
import {
  Boxes, Database, GitBranch, Globe, HardDrive, KeyRound, LineChart, Map, Network, Pencil, Plus, Server, ShieldCheck, Trash2, Workflow,
  type LucideIcon,
} from 'lucide-react'

export const Route = createFileRoute('/apps')({
  beforeLoad: () => {
    if (!useAuth.getState().token) throw redirect({ to: '/login' })
  },
  component: AppsPage,
})

interface AppLink { id: number; name: string; url: string; description: string; group: string; icon: string }
type Draft = Omit<AppLink, 'id'>

// Icon names the API accepts are plain strings; anything unknown falls back to the globe.
const ICONS: Record<string, LucideIcon> = { Boxes, Database, GitBranch, Globe, HardDrive, KeyRound, LineChart, Map, Network, Server, ShieldCheck, Workflow }

// Suggestions that fill the form; only the address is left to type.
const PRESETS: Draft[] = [
  { name: 'Argo CD', url: '', description: 'GitOps: what the cluster should run', group: 'Cluster', icon: 'Workflow' },
  { name: 'MinIO', url: '', description: 'Object storage console', group: 'Cluster', icon: 'HardDrive' },
  { name: 'Headlamp', url: '', description: 'Kubernetes dashboard', group: 'Cluster', icon: 'Boxes' },
  { name: 'Grafana', url: '', description: 'Metrics and dashboards', group: 'Cluster', icon: 'LineChart' },
  { name: 'NetBird', url: '', description: 'Mesh peers, policies, DNS', group: 'Network', icon: 'Network' },
  { name: 'Proxmox', url: '', description: 'Virtual machines', group: 'Infrastructure', icon: 'Server' },
  { name: 'Forgejo', url: '', description: 'Git repositories', group: 'Infrastructure', icon: 'GitBranch' },
  { name: 'Keycloak', url: '', description: 'Single sign-on', group: 'Infrastructure', icon: 'KeyRound' },
  { name: 'TAK admin', url: '', description: 'TAK Server console', group: 'C2', icon: 'Map' },
]

// Sample tiles for the local dev preview only; real tiles always win.
const DEMO: AppLink[] = [
  { id: -1, name: 'Argo CD', url: 'https://argocd.demo.lan', description: 'GitOps: what the cluster should run', group: 'Cluster', icon: 'Workflow' },
  { id: -2, name: 'MinIO', url: 'https://minio.demo.lan', description: 'Object storage console', group: 'Cluster', icon: 'HardDrive' },
  { id: -3, name: 'Proxmox', url: 'https://proxmox.demo.lan:8006', description: 'Virtual machines', group: 'Infrastructure', icon: 'Server' },
]

const EMPTY: Draft = { name: '', url: '', description: '', group: 'Cluster', icon: 'Globe' }

function AppsPage() {
  const role = useAuth((s) => s.role)
  const canEdit = role === 'admin' || role === 'superadmin'
  const [editing, setEditing] = useState<{ id: number | null; draft: Draft } | null>(null)
  const list = useLoad(async () => {
    const data = await apiJson<{ links: AppLink[] }>('/api/app-links')
    return import.meta.env.DEV && data.links.length === 0 ? DEMO : data.links
  })
  // The dots are extra: without an answer a tile says "Not checked".
  const reach = useLoad(async () => (await apiJson<{ status: Record<string, string> }>('/api/app-links/status')).status, { every: 30000, quiet: true })
  const links = list.load.data
  const status = reach.load.data ?? {}
  const load = () => { void list.reload(); void reach.reload() }

  async function save() {
    if (!editing) return
    const res = await apiFetch(editing.id === null ? '/api/app-links' : `/api/app-links/${editing.id}`, {
      method: editing.id === null ? 'POST' : 'PUT',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(editing.draft),
    })
    if (!res.ok) return notify.error(errorDetail(await res.json().catch(() => null), res))
    setEditing(null)
    load()
  }

  async function remove(link: AppLink) {
    const res = await apiFetch(`/api/app-links/${link.id}`, { method: 'DELETE' })
    if (!res.ok) throw new Error(errorDetail(await res.json().catch(() => null), res))
    void load()
  }

  const [removing, setRemoving] = useState<AppLink | null>(null)
  const groups = [...new Set((links ?? []).map((l) => l.group))]
  const set = (patch: Partial<Draft>) => setEditing((cur) => cur && { ...cur, draft: { ...cur.draft, ...patch } })

  return (
    <Layout>
      <div className="p-4 sm:p-6">
        <PageHeader actions={canEdit && (
          <Button variant="primary" onClick={() => setEditing({ id: null, draft: EMPTY })}>
            <Plus className="size-4" /> Add application
          </Button>
        )} />
        <div className="mb-4 empty:hidden"><LoadView load={list.load} onRetry={() => void list.reload()}>{() => null}</LoadView></div>
        {links && links.length === 0 && (
          <p className="text-sm text-muted">No applications yet.{canEdit ? ' Add the tools you open often: Argo CD, MinIO, Proxmox.' : ' An administrator can add them.'}</p>
        )}
        {groups.map((group) => (
          <section key={group} className="mb-6">
            <h2 className="mb-2 text-xs font-semibold uppercase tracking-wide text-muted">{group}</h2>
            <div className="grid gap-3 sm:grid-cols-2 lg:grid-cols-3 xl:grid-cols-4">
              {links!.filter((l) => l.group === group).map((l) => {
                const Icon = ICONS[l.icon] ?? Globe
                const up = status[String(l.id)]
                return (
                  <div key={l.id} className="relative rounded-lg border border-zinc-200 bg-white transition hover:border-accent-ring dark:border-white/10 dark:bg-hud-1">
                    <a href={l.url} target="_blank" rel="noopener noreferrer" className={`flex items-center gap-3 p-3 ${canEdit && l.id > 0 ? 'pr-20' : ''}`}>
                      <span className="grid size-10 shrink-0 place-items-center rounded-md bg-accent-ring/10 text-link"><Icon className="size-5" /></span>
                      <span className="min-w-0 flex-1">
                        <span className="block truncate text-sm font-medium">{l.name}</span>
                        <span className="block truncate text-xs text-muted">{l.description || l.url}</span>
                      </span>
                      <span role="img" aria-label={up === 'up' ? 'Answers' : up === 'down' ? 'No answer from the gateway' : 'Not checked'} title={up === 'up' ? 'Answers' : up === 'down' ? 'No answer from the gateway' : 'Not checked'}
                        className={`size-2 shrink-0 rounded-full ${up === 'up' ? 'bg-green-500' : up === 'down' ? 'bg-red-500' : 'bg-zinc-400'}`} />
                    </a>
                    {canEdit && l.id > 0 && (
                      <span className="absolute right-2 top-1/2 flex -translate-y-1/2 gap-1">
                        <button type="button" aria-label={`Edit ${l.name}`} onClick={() => setEditing({ id: l.id, draft: { name: l.name, url: l.url, description: l.description, group: l.group, icon: l.icon } })}
                          className="flex size-7 items-center justify-center rounded text-muted hover:bg-zinc-100 dark:hover:bg-white/10"><Pencil className="size-3.5" /></button>
                        <button type="button" aria-label={`Remove ${l.name}`} onClick={() => setRemoving(l)}
                          className="flex size-7 items-center justify-center rounded text-muted hover:bg-zinc-100 dark:hover:bg-white/10"><Trash2 className="size-3.5" /></button>
                      </span>
                    )}
                  </div>
                )
              })}
            </div>
          </section>
        ))}
      </div>

      {editing && (
        <Dialog title={editing.id === null ? 'Add application' : 'Edit application'} onClose={() => setEditing(null)} className="w-[min(32rem,calc(100vw-2rem))]">
            {editing.id === null && (
              <div className="mb-3 flex flex-wrap gap-1.5">
                {PRESETS.map((p) => (
                  <button key={p.name} type="button" onClick={() => set(p)}
                    className="rounded-full border border-zinc-200 px-2 py-0.5 text-xs hover:border-accent-ring dark:border-white/10">{p.name}</button>
                ))}
              </div>
            )}
            <div className="grid gap-2 text-sm">
              {([['name', 'Name', 48], ['url', 'Address (https://…)', 512], ['description', 'Description', 120], ['group', 'Group', 32]] as const).map(([key, label, max]) => (
                <label key={key} className="grid gap-0.5">
                  <span className="text-xs text-muted">{label}</span>
                  <input value={editing.draft[key]} maxLength={max} onChange={(e) => set({ [key]: e.target.value })}
                    className="rounded-md border border-zinc-300 bg-transparent px-2 py-1.5 dark:border-white/15" />
                </label>
              ))}
              <div className="flex flex-wrap gap-1">
                {Object.entries(ICONS).map(([name, Icon]) => (
                  <button key={name} type="button" aria-label={name} aria-pressed={editing.draft.icon === name} onClick={() => set({ icon: name })}
                    className={`grid size-8 place-items-center rounded-md border ${editing.draft.icon === name ? 'border-accent-ring text-link' : 'border-zinc-200 text-muted dark:border-white/10'}`}>
                    <Icon className="size-4" />
                  </button>
                ))}
              </div>
            </div>
            <div className="mt-4 flex justify-end gap-2">
              <Button onClick={() => setEditing(null)}>Cancel</Button>
              <Button variant="primary" onClick={save}>Save</Button>
            </div>
        </Dialog>
      )}
      {removing && (
        <ConfirmDialog title={`Remove the tile "${removing.name}"?`} confirmLabel="Remove" danger onClose={() => setRemoving(null)} onConfirm={() => remove(removing)} />
      )}
    </Layout>
  )
}
