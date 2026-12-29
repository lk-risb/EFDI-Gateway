import { ConfirmDialog } from '@/components/ui/dialog'
import { TableWrap } from '@/components/ui/table'
import { useState } from 'react'
import { LoadView } from '@/components/ui/load-view'
import { useLoad } from '@/hooks/useLoad'
import { Help } from '@/components/ui/field'
import { Button } from '@/components/ui/button'
import { Card } from '@/components/ui/card'
import { apiJson } from '@/lib/api'
import { notify } from '@/lib/notify'
import { useAuth } from '@/store/auth'

interface GatewayRow {
  name: string; url?: string; self: boolean; reachable: boolean; error?: string; last_seen?: number | null
  root?: string; version?: string; release?: string | null; current?: string; on_release?: boolean | null
  services_up?: number; services_down?: number; router?: boolean; disk_pct?: number | null
  cert_days?: number | null; signer_days?: number | null; sync_version?: number; feeds?: string[]; translates?: string[]
}
interface Fleet { me: string; gateways: GatewayRow[]; busy: string[]; ops: string[] }

const OP_LABEL: Record<string, string> = { now: 'Update', rollback: 'Roll back', os: 'OS patch', restart: 'Restart services', health: 'Health check' }
const days = (d?: number | null) => (d === null || d === undefined ? '' : d <= 0 ? 'expired' : `${Math.floor(d)} d`)

// Every gateway in the Gateway Sync list, asked from this one. There is no main gateway: this view works the same on any member, and a member that is
// down shows as unreachable while the others keep working. Actions are signed requests to that gateway's own API, audited on both sides.
export function GatewayFleetCard() {
  const superadmin = useAuth(state => state.role) === 'superadmin'
  const { load, reload } = useLoad(() => apiJson<Fleet>('/api/gateway-sync/fleet'), { every: 30000, quiet: true })
  const data = load.data
  const [busy, setBusy] = useState<string>('')
  const [ask, setAsk] = useState<{ name: string; op: string } | null>(null)

  async function act(name: string, op: string) {
    setBusy(name)
    try {
      await apiJson(`/api/gateway-sync/fleet/${encodeURIComponent(name)}/action`, { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ op }) })
      notify.success(`${OP_LABEL[op] ?? op} started on ${name}`)
      void reload()
    } finally { setBusy('') }
  }

  if (!data) return <Card title="Gateways" className="mb-5"><LoadView load={load} onRetry={reload}>{() => null}</LoadView></Card>
  return (
    <section className="relative mb-5 overflow-hidden rounded-md border border-zinc-200 bg-white p-4 dark:border-white/10 dark:bg-hud-1">
      <h3 className="text-sm font-semibold text-zinc-900 dark:text-zinc-100">Gateways</h3>
      <Help text="The other gateways, seen from this one. If one is down, manage from another."
        more="The list comes from Gateway Sync. Feeds are the C2 targets a gateway sends to now. Translates are the sources it re-keys now (one gateway each, by lease)." />
      {load.error && <LoadView load={load} onRetry={reload}>{() => null}</LoadView>}
      <TableWrap label="Gateways" className="mt-3">
      <table className="w-full min-w-[56rem] text-left text-xs">
        <thead className="text-muted">
          <tr><th className="py-1">Gateway</th><th>State</th><th>Version</th><th>Services</th><th>Router</th><th>Disk</th><th>Cert / signer</th><th>Settings</th><th>Feeds</th><th>Translates</th>{superadmin && <th></th>}</tr>
        </thead>
        <tbody>
          {data.gateways.map(g => (
            <tr key={g.name} className="border-t border-zinc-100 align-top dark:border-white/5">
              <td className="py-1 font-mono">{g.name}{g.self ? ' (this one)' : ''}<div className="text-muted">{g.root}</div></td>
              <td className={g.reachable ? 'text-nominal' : 'text-critical'}>
                {g.reachable ? 'up' : `down${g.last_seen ? `, last seen ${new Date(g.last_seen * 1000).toLocaleString()}` : ''}`}
                {!g.reachable && g.error && <div className="text-muted">{g.error}</div>}
              </td>
              <td>{g.version}{g.release ? <div className={g.on_release ? 'text-nominal' : 'text-warning'}>{g.on_release ? 'on' : 'not on'} {g.release}</div> : null}</td>
              <td>{g.reachable ? <span className={g.services_down ? 'text-warning' : ''}>{g.services_up} up{g.services_down ? `, ${g.services_down} down` : ''}</span> : ''}</td>
              <td>{g.reachable ? (g.router ? 'ok' : <span className="text-critical">no answer</span>) : ''}</td>
              <td className={(g.disk_pct ?? 0) >= 85 ? 'text-warning' : ''}>{g.disk_pct ?? ''}{g.disk_pct !== undefined && g.disk_pct !== null ? '%' : ''}</td>
              <td>{days(g.cert_days)}{g.signer_days !== undefined ? ` / ${days(g.signer_days)}` : ''}</td>
              <td>{g.sync_version ?? ''}</td>
              <td className="font-mono">{(g.feeds ?? []).join(', ')}</td>
              <td className="font-mono">{(g.translates ?? []).join(', ')}</td>
              {superadmin && (
                <td className="space-x-1 whitespace-nowrap">
                  {data.ops.map(op => (
                    <Button key={op} size="sm" disabled={!g.reachable || busy === g.name || data.busy.includes(g.name.toLowerCase())} onClick={() => setAsk({ name: g.name, op })}>{OP_LABEL[op] ?? op}</Button>
                  ))}
                </td>
              )}
            </tr>
          ))}
        </tbody>
      </table>
      </TableWrap>
      {ask && (
        <ConfirmDialog title={`${OP_LABEL[ask.op] ?? ask.op} on ${ask.name}?`} confirmLabel={OP_LABEL[ask.op] ?? ask.op} onClose={() => setAsk(null)} onConfirm={() => act(ask.name, ask.op)} />
      )}
    </section>
  )
}
