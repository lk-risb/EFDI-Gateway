import { Button } from '@/components/ui/button'
import { LoadView } from '@/components/ui/load-view'
import { TableWrap } from '@/components/ui/table'
import { useLoad } from '@/hooks/useLoad'
import { createFileRoute, redirect } from '@tanstack/react-router'
import { CheckCircle2, Clock3, RotateCw, ShieldAlert } from 'lucide-react'
import { Layout } from '@/components/Layout'
import { PageHeader } from '@/components/PageHeader'
import { StatusPill } from '@/components/StatusPill'
import { apiJson } from '@/lib/api'
import { useAuth } from '@/store/auth'

export const Route = createFileRoute('/changes')({
  beforeLoad: () => {
    const { token, role } = useAuth.getState()
    if (!token) throw redirect({ to: '/login' })
    if (role !== 'admin' && role !== 'superadmin') throw redirect({ to: '/' })
  },
  component: ChangesPage,
})

interface ConfigRevision {
  id: string
  target_namespace: string
  version: number
  source: string
  state: string
  config_sha256: string
  detail: string | null
  created_at: string
  completed_at: string | null
}

function stateTone(state: string): 'ok' | 'warn' | 'bad' {
  if (state === 'applied') return 'ok'
  if (state === 'pending' || state === 'validating') return 'warn'
  return 'bad'
}

function ChangesPage() {
  const { load, reload } = useLoad(() => apiJson<ConfigRevision[]>('/api/config-revisions'), { every: 5000 })
  const revisions = load.data

  const pending = revisions?.filter(item => item.state === 'pending' || item.state === 'validating').length ?? 0
  const failed = revisions?.filter(item => !['pending', 'validating', 'applied'].includes(item.state)).length ?? 0

  return (
    <Layout>
      <div className="p-4 sm:p-6">
        <PageHeader count={revisions?.length} countLabel="revisions" actions={
          <Button onClick={() => void reload()}><RotateCw size={14} /> Refresh</Button>
        } />

        <div className="mb-5 grid gap-3 sm:grid-cols-3">
          <div className="hud-card hud-glass border border-zinc-200 dark:border-white/10 p-4"><p className="hud-label text-[10px] text-muted">Pending</p><p className="mt-2 flex items-center gap-2 text-2xl font-display"><Clock3 size={18} className="text-warning" />{revisions ? pending : '–'}</p></div>
          <div className="hud-card hud-glass border border-zinc-200 dark:border-white/10 p-4"><p className="hud-label text-[10px] text-muted">Applied</p><p className="mt-2 flex items-center gap-2 text-2xl font-display"><CheckCircle2 size={18} className="text-nominal" />{revisions?.filter(item => item.state === 'applied').length ?? '–'}</p></div>
          <div className="hud-card hud-glass border border-zinc-200 dark:border-white/10 p-4"><p className="hud-label text-[10px] text-muted">Attention</p><p className="mt-2 flex items-center gap-2 text-2xl font-display"><ShieldAlert size={18} className="text-critical" />{revisions ? failed : '–'}</p></div>
        </div>

        <TableWrap label="Configuration revisions" className="rounded-md border border-zinc-200 bg-white dark:border-white/10 dark:bg-hud-1">
          <div className="min-w-[40rem]">
          <div className="grid grid-cols-[minmax(10rem,1.2fr)_7rem_9rem_minmax(9rem,1fr)] gap-3 border-b border-zinc-200 px-4 py-3 text-[10px] text-muted dark:border-white/10 hud-label">
            <span>Managed router</span><span>State</span><span>Delivery</span><span>Revision</span>
          </div>
            <LoadView load={load} onRetry={() => void reload()} isEmpty={r => r.length === 0} empty="No managed router has received a configuration from this gateway. Revisions appear here when you send one to an enrolled router.">
              {list => list.map(revision => (

            <div key={revision.id} className="grid grid-cols-[minmax(10rem,1.2fr)_7rem_9rem_minmax(9rem,1fr)] gap-3 border-b border-zinc-100 px-4 py-3 text-xs last:border-0 dark:border-white/5">
              <div className="min-w-0"><p className="truncate font-mono text-zinc-800 dark:text-zinc-200">{revision.target_namespace}</p><p className="mt-1 text-muted">{new Date(revision.created_at).toLocaleString()}</p>{revision.detail && <p className="mt-1 truncate text-critical" title={revision.detail}>{revision.detail}</p>}</div>
              <div><StatusPill text={revision.state} tone={stateTone(revision.state)} /></div>
              <span className="text-muted">{revision.source}</span>
              <div className="min-w-0 font-mono text-muted"><p>v{revision.version}</p><p className="truncate" title={revision.config_sha256}>{revision.config_sha256.slice(0, 16)}…</p></div>
            </div>
              ))}
            </LoadView>
          </div>
        </TableWrap>
      </div>
    </Layout>
  )
}
