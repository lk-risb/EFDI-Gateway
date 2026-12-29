import { Button } from '@/components/ui/button'
import { Card } from '@/components/ui/card'
import { LoadView } from '@/components/ui/load-view'
import { useConfirm } from '@/hooks/useConfirm'
import { useLoad } from '@/hooks/useLoad'
import { apiJson } from '@/lib/api'
import { notify } from '@/lib/notify'
import { useAuth } from '@/store/auth'

interface GatewayUpdate { wanted: string; current: string; waiting: string; window: string; last: { state?: string; to?: string; rc?: number }; news?: { repositories: { name: string; newest: string; error: string }[] } }
type Order = 'now' | 'rollback' | 'os'

function useGatewayUpdate() {
  const { load, reload } = useLoad(() => apiJson<GatewayUpdate>('/api/fleet/signers/gateway-update'), { every: 30000, quiet: true })
  const [dialog, ask] = useConfirm()
  const order = (action: Order, title: string, label: string, text: string) => ask({
    title, label, body: <p>{text}</p>,
    run: async () => {
      const out = await apiJson<{ started: string }>('/api/fleet/signers/gateway-update', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ action }) })
      notify.success(`Started: ${out.started}. The console restarts during an update.`)
    },
  })
  return { load, reload, gw: load.data, dialog, order }
}

export function GatewayUpdateCard() {
  const superadmin = useAuth(state => state.role) === 'superadmin'
  const { load, reload, gw, dialog, order } = useGatewayUpdate()
  return (
    <Card title="Version and update" className="mb-5">
      {dialog}
      <LoadView load={load} onRetry={reload}>{() => null}</LoadView>
      {gw && (
        <p className="text-sm">
          This gateway: on <b>{gw.current || 'unknown'}</b>{gw.wanted ? <>, declared release <b>{gw.wanted}</b></> : ''}. {gw.waiting === 'starting' ? 'Updating now.' : gw.waiting}
          {gw.window ? ` Maintenance window ${gw.window}.` : ''}{gw.last?.state ? ` Last update: ${gw.last.to} ${gw.last.state}${gw.last.rc ? ` (exit ${gw.last.rc})` : ''}.` : ''}
        </p>
      )}
      {!!gw?.news?.repositories.length && (
        <p className="mt-1 text-xs text-muted">
          Newest releases: {gw.news.repositories.map(r => `${r.name} ${r.newest || 'none'}${r.error ? ` (${r.error})` : ''}`).join(' · ')}. The signature is checked at the install.
        </p>
      )}
      {superadmin && gw && (
        <Button variant="primary" className="mt-3" disabled={!gw.wanted || gw.wanted === gw.current} onClick={() => order('now', `Update this gateway to ${gw.wanted} now?`, 'Update', 'This is outside the maintenance window. Services restart.')}>Update gateway now</Button>
      )}
    </Card>
  )
}

/** The two rare orders, away from the everyday update. */
export function GatewayPatchCard() {
  const { load, reload, gw, dialog, order } = useGatewayUpdate()
  return (
    <Card title="Roll back and patch" description="Rare. Both ask first.">
      {dialog}
      <LoadView load={load} onRetry={reload}>{() => null}</LoadView>
      {gw && (
        <div className="flex flex-wrap gap-2">
          <Button variant="danger" onClick={() => order('rollback', 'Move this gateway back to its previous version?', 'Roll back', 'Services restart.')}>Roll back gateway</Button>
          <Button onClick={() => order('os', 'Patch the operating system of this gateway now?', 'Patch', 'This does not reboot the gateway.')}>Patch gateway OS</Button>
        </div>
      )}
    </Card>
  )
}
