import { useState } from 'react'
import { Play, RefreshCw } from 'lucide-react'
import { Button } from '@/components/ui/button'
import { Card } from '@/components/ui/card'
import { LoadView } from '@/components/ui/load-view'
import { useLoad } from '@/hooks/useLoad'
import { apiJson, errorMessage } from '@/lib/api'
import { notify } from '@/lib/notify'

interface Runtime { services: { name: string; running: boolean; status: string }[]; control_port: number }

/** The router container, which Runtime Control does not list. The server refuses to stop it, so there is no Stop. */
export function RouterProcessCard() {
  const runtime = useLoad(() => apiJson<Runtime>('/api/runtime'))
  const [busy, setBusy] = useState(false)
  const routers = (data: Runtime) => data.services.filter((s) => s.name.startsWith('zenoh'))

  async function start(name: string) {
    setBusy(true)
    try {
      const answer = await apiJson<{ ok?: boolean; output?: string }>(`/api/runtime/services/${name}/start`, { method: 'POST' })
      if (answer.ok === false) throw new Error(answer.output || `${name} did not start`)
      notify.success(`${name} start requested`)
      await runtime.reload()
    } catch (e) {
      notify.error(errorMessage(e))
    } finally {
      setBusy(false)
    }
  }

  return (
    <Card title="Router process" action={<Button size="sm" onClick={() => void runtime.reload()}><RefreshCw size={13} /> Refresh</Button>}>
      <LoadView load={runtime.load} onRetry={() => void runtime.reload()} isEmpty={(d) => routers(d).length === 0} empty="The control agent reports no router process.">{(data) => (
        <>
          <ul className="space-y-2">
            {routers(data).map((s) => (
              <li key={s.name} className="flex flex-wrap items-center gap-3 text-sm">
                <span className="font-mono">{s.name}</span>
                <span className={s.running ? 'text-nominal' : 'text-warning'}>{s.running ? 'running' : 'stopped'}</span>
                <Button size="sm" className="ml-auto" aria-label={`Start ${s.name}`} disabled={busy || s.running} onClick={() => void start(s.name)}><Play size={13} /> Start</Button>
              </li>
            ))}
          </ul>
          <p className="mt-3 text-xs text-muted">Control agent: 127.0.0.1:{data.control_port}</p>
        </>
      )}</LoadView>
    </Card>
  )
}
