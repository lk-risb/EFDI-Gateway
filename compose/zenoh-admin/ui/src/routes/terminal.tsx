import {createFileRoute, redirect} from '@tanstack/react-router'
import {Layout} from '@/components/Layout'
import {PageHeader} from '@/components/PageHeader'
import {StreamsPanel} from '@/components/StreamsPanel'
import {useAuth} from '@/store/auth'

export const Route = createFileRoute('/terminal')({
  beforeLoad: () => {
    if (!useAuth.getState().token) throw redirect({to: '/login'})
  },
  component: TerminalPage,
})

function TerminalPage() {
  return (
    <Layout>
      <div className="p-6">
        <PageHeader />
        <div className="mt-4">
          <StreamsPanel />
        </div>
      </div>
    </Layout>
  )
}
