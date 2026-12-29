import { createFileRoute, redirect } from '@tanstack/react-router'
import { Layout } from '@/components/Layout'
import { PageHeader } from '@/components/PageHeader'
import { LatencyTab } from '@/components/traffic/LatencyTab'
import { LiveTab } from '@/components/traffic/LiveTab'
import { TopicsTab } from '@/components/traffic/TopicsTab'
import { VolumeTab } from '@/components/traffic/VolumeTab'
import { Tabs } from '@/components/ui/tabs'
import { useAuth } from '@/store/auth'

export const Route = createFileRoute('/flow')({
  validateSearch: (search: Record<string, unknown>): { tab?: string } => (typeof search.tab === 'string' ? { tab: search.tab } : {}),
  beforeLoad: () => {
    if (!useAuth.getState().token) throw redirect({ to: '/login' })
  },
  component: FlowPage,
})

function FlowPage() {
  const role = useAuth(state => state.role)
  const { tab } = Route.useSearch()
  // The live figures are admin only; the topic catalog is for every signed-in role.
  const admin = role === 'admin' || role === 'superadmin'
  return (
    <Layout>
      <div className="p-4 sm:p-6">
        <PageHeader />
        <Tabs label="Traffic sections" initial={tab} tabs={[
          ...(admin ? [
            { id: 'live', label: 'Live', content: <LiveTab /> },
            { id: 'latency', label: 'Latency and peers', content: <LatencyTab /> },
            { id: 'volume', label: 'Bandwidth and history', content: <VolumeTab /> },
          ] : []),
          { id: 'topics', label: 'Topics', content: <TopicsTab /> },
        ]} />
      </div>
    </Layout>
  )
}
