import { LoadView } from '@/components/ui/load-view'
import { useLoad } from '@/hooks/useLoad'
import { Card } from '@/components/ui/card'
import { createFileRoute, redirect } from '@tanstack/react-router'
import { Layout } from '@/components/Layout'
import { PageHeader } from '@/components/PageHeader'
import { apiJson } from '@/lib/api'
import { useAuth } from '@/store/auth'
import { useMode } from '@/store/mode'

export const Route = createFileRoute('/cluster')({
  beforeLoad: () => {
    if (!useAuth.getState().token) throw redirect({ to: '/login' })
    useMode.getState().setMode('cluster')
  },
  component: ClusterPage,
})

interface ClusterNode { name: string; ready: boolean; cpu_percent: number | null; memory_percent: number | null }
interface ClusterApp { name: string; sync: string; health: string }
interface ClusterState {
  connected: boolean
  reason?: string
  nodes: ClusterNode[]
  applications: ClusterApp[]
  pods: { running: number; failing: number }
}

// Sample cluster for the local dev preview only (the import of this file's data is behind import.meta.env.DEV).
const DEMO: ClusterState = {
  connected: true,
  nodes: [{ name: 'efdi-k3s-1', ready: true, cpu_percent: 14, memory_percent: 41 }],
  applications: [
    { name: 'apps', sync: 'Synced', health: 'Healthy' },
    { name: 'external-secrets', sync: 'Synced', health: 'Healthy' },
    { name: 'postgres', sync: 'OutOfSync', health: 'Progressing' },
  ],
  pods: { running: 18, failing: 1 },
}


function ClusterPage() {
  const { load, reload } = useLoad(async () => {
    const data = await apiJson<ClusterState>('/api/cluster')
    return import.meta.env.DEV && !data.connected ? DEMO : data
  }, { every: 10000 })


  return (
    <Layout>
      <div className="p-4 md:p-5">
        <PageHeader />
        <LoadView load={load} onRetry={() => void reload()}>{state => !state.connected ? (
          <Card flush title="Not connected">
            <p className="px-4 py-3 text-sm text-muted">{state.reason}</p>
          </Card>
        ) : (
          <div className="grid gap-4 lg:grid-cols-3">
            <Card flush title="Nodes">
              <ul className="divide-y divide-zinc-200 dark:divide-white/10">
                {state.nodes.map((n) => (
                  <li key={n.name} className="flex items-center gap-3 px-4 py-2 text-sm">
                    <span aria-hidden="true" className={`size-2 rounded-full ${n.ready ? 'bg-green-500' : 'bg-red-500'}`} />
                    <span className="flex-1 truncate">{n.name}</span>
                    <span className={n.ready ? 'text-xs text-nominal' : 'text-xs font-medium text-critical'}>{n.ready ? 'ready' : 'not ready'}</span>
                    <span className="text-xs text-muted">CPU {n.cpu_percent ?? '—'}% · RAM {n.memory_percent ?? '—'}%</span>
                  </li>
                ))}
              </ul>
            </Card>
            <Card flush title="Argo CD applications">
              <ul className="divide-y divide-zinc-200 dark:divide-white/10">
                {state.applications.map((a) => (
                  <li key={a.name} className="flex items-center gap-3 px-4 py-2 text-sm">
                    <span className={`size-2 rounded-full ${a.sync === 'Synced' && a.health === 'Healthy' ? 'bg-green-500' : 'bg-yellow-500'}`} />
                    <span className="flex-1 truncate">{a.name}</span>
                    <span className="text-xs text-muted">{a.sync} · {a.health}</span>
                  </li>
                ))}
              </ul>
            </Card>
            <Card flush title="Pods">
              <p className="px-4 py-3 text-sm">
                <span className="font-medium">{state.pods.running}</span> running ·{' '}
                <span className={state.pods.failing ? 'font-medium text-critical' : ''}>{state.pods.failing}</span> failing
              </p>
            </Card>
          </div>
        )}</LoadView>
      </div>
    </Layout>
  )
}
