import { LoadView } from '@/components/ui/load-view'
import { useLoad } from '@/hooks/useLoad'
import { TableWrap } from '@/components/ui/table'
import { createFileRoute, redirect } from '@tanstack/react-router'
import { Layout } from '@/components/Layout'
import { PageHeader } from '@/components/PageHeader'
import { apiJson } from '@/lib/api'
import { useAuth } from '@/store/auth'
import { TableSkeletonRows } from '@/components/Skeleton'

export const Route = createFileRoute('/audit-log')({
  beforeLoad: () => {
    const { token, role } = useAuth.getState()
    if (!token) throw redirect({ to: '/login' })
    if (role !== 'superadmin') throw redirect({ to: '/' })
  },
  component: AuditLogPage,
})

interface AuditEntry { id: string; username: string; action: string; detail: string | null; timestamp: string }

// Actions whose name alone does not tell what happened.
const ACTION_LABELS: Record<string, string> = { session_ended_by_sso: 'Session ended by single sign-on' }

function AuditLogPage() {
  const { load, reload } = useLoad(async () => (await apiJson<{ entries: AuditEntry[] }>('/api/audit-log')).entries)
  return (
    <Layout>
      <div className="p-4 sm:p-6">
        <PageHeader count={load.data?.length} countLabel="entries" />
        <LoadView load={load} onRetry={() => void reload()} isEmpty={e => e.length === 0} empty="No activity recorded yet."
          skeleton={<table className="w-full text-sm"><tbody><TableSkeletonRows columns={4} /></tbody></table>}>
          {entries => (
            <TableWrap label="Audit log" className="border border-zinc-200 hud-glass dark:border-white/10">
              <table className="w-full min-w-[640px] text-sm">
                <thead className="bg-zinc-100 text-muted dark:bg-hud-2"><tr>{['Time', 'User', 'Action', 'Detail'].map(h => <th key={h} className="px-4 py-3 text-left font-medium hud-label text-xs">{h}</th>)}</tr></thead>
                <tbody className="divide-y divide-zinc-200 dark:divide-white/10">{entries.map(entry => (
                  <tr key={entry.id} className="bg-zinc-50 hover:bg-zinc-100/50 dark:bg-hud-0 dark:hover:bg-white/[0.03]">
                    <td className="whitespace-nowrap px-4 py-3 text-muted">{new Date(entry.timestamp).toLocaleString()}</td>
                    <td className="px-4 py-3 font-mono">{entry.username}</td>
                    <td className="px-4 py-3 text-zinc-700 dark:text-zinc-300">{ACTION_LABELS[entry.action] ?? entry.action}</td>
                    <td className="px-4 py-3 font-mono text-muted">{entry.detail ?? '—'}</td>
                  </tr>
                ))}</tbody>
              </table>
            </TableWrap>
          )}
        </LoadView>
      </div>
    </Layout>
  )
}
