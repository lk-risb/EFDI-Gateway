import { createFileRoute, redirect } from '@tanstack/react-router'
import { Layout } from '@/components/Layout'
import { PageHeader } from '@/components/PageHeader'
import { Tabs } from '@/components/ui/tabs'
import { BackupCard } from '@/components/BackupCard'
import { GatewayFleetCard } from '@/components/GatewayFleetCard'
import { GatewaySyncCard } from '@/components/GatewaySyncCard'
import { GatewayPatchCard, GatewayUpdateCard } from '@/components/GatewayUpdate'
import { HostHealthCard, StepTokenCard } from '@/components/HostOpsCard'
import { useAuth } from '@/store/auth'

export const Route = createFileRoute('/gateways')({
  validateSearch: (search: Record<string, unknown>): { tab?: string } => (typeof search.tab === 'string' ? { tab: search.tab } : {}),
  beforeLoad: () => {
    const { token, role } = useAuth.getState()
    if (!token) throw redirect({ to: '/login' })
    if (role !== 'admin' && role !== 'superadmin') throw redirect({ to: '/' })
  },
  component: GatewaysPage,
})

function GatewaysPage() {
  const superadmin = useAuth(state => state.role) === 'superadmin'
  const { tab } = Route.useSearch()
  return (
    <Layout>
      <div className="p-4 sm:p-6">
        <PageHeader />
        <Tabs label="Gateway sections" initial={tab} tabs={[
          { id: 'status', label: 'Status', content: <><GatewayUpdateCard /><HostHealthCard /><GatewayFleetCard /></> },
          { id: 'sync', label: 'Gateway Sync', content: <GatewaySyncCard /> },
          ...(superadmin ? [
            { id: 'backups', label: 'Backups', content: <BackupCard /> },
            { id: 'maintenance', label: 'Maintenance', content: <><StepTokenCard /><GatewayPatchCard /></> },
          ] : []),
        ]} />
      </div>
    </Layout>
  )
}
