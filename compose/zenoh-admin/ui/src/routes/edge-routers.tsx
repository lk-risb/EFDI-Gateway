import { createFileRoute, redirect } from '@tanstack/react-router'
import { Layout } from '@/components/Layout'
import { PageHeader } from '@/components/PageHeader'
import { Tabs } from '@/components/ui/tabs'
import { DeployCredentialsCard } from '@/components/DeployCredentialsCard'
import { EdgeControlCard } from '@/components/EdgeControlCard'
import { FleetCommands } from '@/components/FleetCommands'
import { FleetIntentCard } from '@/components/FleetIntentCard'
import { FleetRegistryCard } from '@/components/FleetRegistryCard'
import { FleetRoutersCard } from '@/components/FleetRoutersCard'
import { PendingEdgesCard } from '@/components/PendingEdgesCard'
import { ReleaseSignersCard } from '@/components/ReleaseSignersCard'
import { useAuth } from '@/store/auth'

export const Route = createFileRoute('/edge-routers')({
  beforeLoad: () => {
    const { token, role } = useAuth.getState()
    if (!token) throw redirect({ to: '/login' })
    if (role !== 'admin' && role !== 'superadmin') throw redirect({ to: '/' })
  },
  component: EdgeRoutersPage,
})

function EdgeRoutersPage() {
  const superadmin = useAuth(state => state.role) === 'superadmin'
  return (
    <Layout>
      <div className="p-4 sm:p-6">
        <PageHeader />
        <Tabs label="Edge router sections" tabs={[
          { id: 'routers', label: 'Routers', content: <><PendingEdgesCard /><FleetRoutersCard /></> },
          { id: 'commands', label: 'Commands', content: <div className="space-y-5">{superadmin && <EdgeControlCard />}<FleetCommands /></div> },
          { id: 'rollout', label: 'Rollout', content: <FleetIntentCard /> },
          { id: 'setup', label: 'Setup', content: <><FleetRegistryCard />{superadmin && <><ReleaseSignersCard /><DeployCredentialsCard /></>}</> },
        ]} />
      </div>
    </Layout>
  )
}
