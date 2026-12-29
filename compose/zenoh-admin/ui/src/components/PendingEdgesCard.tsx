import { useRef, useState } from 'react'
import { LoadView } from '@/components/ui/load-view'
import { useLoad } from '@/hooks/useLoad'
import { useConfirm } from '@/hooks/useConfirm'
import { Button } from '@/components/ui/button'
import { TableWrap } from '@/components/ui/table'
import { Card } from '@/components/ui/card'
import { Field, inputClass } from '@/components/ui/field'
import { apiJson, errorMessage } from '@/lib/api'
import { notify } from '@/lib/notify'
import { useAuth } from '@/store/auth'

interface Waiting { name: string; address: string; via: string; first_seen: string | null; last_seen: string | null; behind?: string | null }
interface Pending { waiting: Waiting[]; stale: string[]; stale_edge_days: number; prefix: string }

const post = (url: string, body: unknown) => apiJson(url, { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body) })

// Edge routers that asked this gateway for the fleet intent or the deploy credential while not on the Edge routers list, and listed ones gone quiet.
// Approving adds the router to Edge routers through the normal config apply (and Gateway Sync shares it); nothing is admitted or removed by itself.
export function PendingEdgesCard() {
  const superadmin = useAuth(state => state.role) === 'superadmin'
  const { load, reload } = useLoad(() => apiJson<Pending>('/api/fleet/pending'), { every: 30000, quiet: true })
  const data = load.data
  const [roots, setRoots] = useState<Record<string, string>>({})
  const [dialog, ask] = useConfirm()
  const reason = useRef('')
  const words = useRef('')

  // Behind an inter the name is already the full root.
  const listed = (w: Waiting) => roots[w.name] ?? (w.behind ? w.name : `${data?.prefix}/${w.name}`)

  function approve(w: Waiting) {
    const { name } = w
    const root = listed(w).trim()
    ask({
      title: `Add ${root} to the Edge routers list?`, label: 'Approve', body: <p>The router config is applied again (services restart).</p>,
      run: async () => { await post(`/api/fleet/pending/${encodeURIComponent(name)}/approve`, { root }); notify.success(`${name} approved`); void reload() },
    })
  }
  async function reject(name: string) {
    try { await post(`/api/fleet/pending/${encodeURIComponent(name)}/reject`, {}); void reload() } catch (error) { notify.error(errorMessage(error)) }
  }
  function remove(root: string) {
    const name = root.split('/').pop() ?? root
    reason.current = words.current = ''
    ask({
      title: `Remove ${root}?`, label: 'Remove', danger: true,
      body: (
        <>
          <p>It leaves the Edge routers list and its register entry is revoked. This is final.</p>
          <Field label="Why is it removed? (at least 5 characters)"><input className={inputClass} onChange={e => { reason.current = e.target.value }} /></Field>
          <Field label={`Type CUT ${name} to confirm`}><input className={inputClass} autoComplete="off" onChange={e => { words.current = e.target.value }} /></Field>
        </>
      ),
      run: async () => {
        if (!reason.current) throw new Error('Say why it is removed')
        if (words.current !== `CUT ${name}`) throw new Error(`Type exactly: CUT ${name}`)
        await post('/api/config/cut', { kind: 'edge', name, reason: reason.current, confirm: `CUT ${name}` })
        notify.success(`${root} removed`); void reload()
      },
    })
  }

  if (!data) {
    if (!load.error) return null
    return <Card title="Edge routers needing a decision" className="mb-5"><LoadView load={load} onRetry={reload}>{() => null}</LoadView></Card>
  }
  if (data.waiting.length === 0 && data.stale.length === 0) return dialog
  return (
    <section className="relative mb-5 overflow-hidden rounded-md border border-amber-300 bg-white p-4 dark:border-amber-500/30 dark:bg-hud-1">
      <h3 className="text-sm font-semibold text-zinc-900 dark:text-zinc-100">Edge routers needing a decision</h3>
      {dialog}
      {load.error && <LoadView load={load} onRetry={reload}>{() => null}</LoadView>}
      {data.waiting.length > 0 && (
        <>
          <p className="mt-1 text-xs text-muted">Waiting for approval: these have an EFDI certificate and asked this gateway for the fleet intent or the deploy credential, but are not on the Edge routers list. Check the name before approving.</p>
          <TableWrap label="Waiting routers" className="mt-2">
          <table className="w-full min-w-[44rem] text-left text-xs">
            <thead className="text-muted"><tr><th className="py-1">Certificate name</th><th>Address</th><th>Asked for</th><th>First / last seen</th><th>Root to list</th>{superadmin && <th></th>}</tr></thead>
            <tbody>
              {data.waiting.map(w => (
                <tr key={w.name} className="border-t border-zinc-100 dark:border-white/5">
                  <td className="py-1 font-mono">{w.name}{w.behind && <div className="font-sans text-muted">behind {w.behind}</div>}</td><td>{w.address}</td><td>{w.via}</td>
                  <td>{w.first_seen ? new Date(w.first_seen).toLocaleString() : ''} / {w.last_seen ? new Date(w.last_seen).toLocaleString() : ''}</td>
                  <td><input aria-label={`Root to list for ${w.name}`} value={listed(w)} onChange={e => setRoots({ ...roots, [w.name]: e.target.value })} disabled={!superadmin}
                    className="min-h-6 w-56 rounded border border-zinc-300 bg-white px-1 py-0.5 font-mono dark:border-white/15 dark:bg-hud-2" /></td>
                  {superadmin && <td className="space-x-1 whitespace-nowrap">
                    <Button variant="primary" size="sm" onClick={() => approve(w)}>Approve</Button>
                    <Button size="sm" onClick={() => reject(w.name)}>Reject</Button>
                  </td>}
                </tr>
              ))}
            </tbody>
          </table>
          </TableWrap>
        </>
      )}
      {data.stale.length > 0 && (
        <>
          <p className="mt-3 text-xs text-muted">On the Edge routers list but not heard for {data.stale_edge_days}+ days. Nothing is removed by itself: an edge may just be away.</p>
          <ul className="mt-1 space-y-1 text-xs">
            {data.stale.map(root => (
              <li key={root} className="flex flex-wrap items-center gap-2 break-all font-mono">{root}
                {superadmin && <Button variant="danger" size="sm" aria-label={`Remove ${root}`} onClick={() => remove(root)}>Remove</Button>}
              </li>
            ))}
          </ul>
        </>
      )}
    </section>
  )
}
