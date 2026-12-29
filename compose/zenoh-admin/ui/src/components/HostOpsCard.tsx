import { useState } from 'react'
import { Button } from '@/components/ui/button'
import { Card } from '@/components/ui/card'
import { Help } from '@/components/ui/field'
import { LoadView } from '@/components/ui/load-view'
import { useLoad } from '@/hooks/useLoad'
import { useConfirm } from '@/hooks/useConfirm'
import { apiFetch, apiJson, errorMessage } from '@/lib/api'
import { notify } from '@/lib/notify'
import { useAuth } from '@/store/auth'

interface Health { last: { state?: string; rc?: number; at?: number }; output: string }

const field = 'mt-1 block max-w-full rounded-md border border-zinc-300 bg-white px-2 py-1 text-sm dark:border-white/15 dark:bg-hud-2'

// Host jobs of this gateway that used to need a shell: the health check, a download of every service log, and a one-time certificate token.
export function HostHealthCard() {
  return useAuth(state => state.role) === 'superadmin' ? <HostHealth /> : null
}

export function StepTokenCard() {
  return useAuth(state => state.role) === 'superadmin' ? <StepToken /> : null
}

function HostHealth() {
  const { load, reload } = useLoad(() => apiJson<Health>('/api/host/health-check'), { every: 10000, quiet: true })
  const health = load.data
  const [dialog, ask] = useConfirm()

  const runHealth = () => ask({
    title: 'Run the health check?', label: 'Run', body: <p>It restarts services it finds broken and takes a few minutes.</p>,
    run: async () => { await apiJson('/api/host/health-check', { method: 'POST' }); notify.success('Health check started'); void reload() },
  })

  async function downloadLogs() {
    try {
      const response = await apiFetch('/api/host/logs-archive')
      if (!response.ok) throw new Error((await response.json().catch(() => ({})))?.detail ?? `HTTP ${response.status}`)
      const url = URL.createObjectURL(await response.blob())
      const link = document.createElement('a')
      link.href = url; link.download = `efdi-logs-${new Date().toISOString().slice(0, 16).replace(/[:T]/g, '-')}.tar.gz`; link.click()
      URL.revokeObjectURL(url)
    } catch (error) { notify.error(errorMessage(error)) }
  }

  const running = health?.last?.state === 'running'

  return (
    <Card title="Health check and logs" className="mb-5">
      {dialog}
      <div className="mt-3 empty:hidden"><LoadView load={load} onRetry={reload}>{() => null}</LoadView></div>
      <div className="mt-3 flex flex-wrap items-center gap-3">
        <Button variant="primary" disabled={running} onClick={runHealth}>{running ? 'Health check running…' : 'Run health check'}</Button>
        <Button onClick={downloadLogs}>Download all logs</Button>
        {health?.last?.state === 'done' && <span className="text-xs text-muted">Last check: {health.last.rc === 0 ? 'passed' : `failed (exit ${health.last.rc})`}, {health.last.at ? new Date(health.last.at * 1000).toLocaleString() : ''}</span>}
      </div>
      {health?.output && <pre tabIndex={0} aria-label="Health check output" className="mt-3 max-h-64 overflow-auto rounded-md bg-zinc-950 p-3 text-xs text-zinc-200">{health.output}</pre>}
    </Card>
  )
}

function StepToken() {
  const [token, setToken] = useState({ name: '', fingerprint: '', password: '', provisioner: '', sans: '', ca_url: '' })
  const [made, setMade] = useState<{ name: string; token: string } | null>(null)
  const [busy, setBusy] = useState(false)

  async function makeToken(event: React.FormEvent) {
    event.preventDefault()
    setBusy(true); setMade(null)
    try {
      const out = await apiJson<{ name: string; token: string }>('/api/host/step-token', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(token) })
      setMade(out); setToken({ ...token, password: '' })
    } catch (error) { notify.error(errorMessage(error)) } finally { setBusy(false) }
  }
  const set = (key: keyof typeof token) => (e: React.ChangeEvent<HTMLInputElement>) => setToken({ ...token, [key]: e.target.value })

  return (
    <Card title="One-time certificate token" description="Lets one machine get its certificate." className="mb-5">
      <form onSubmit={makeToken} className="space-y-3">
        <Help more="The token is valid a few minutes, usable once and only for that name. The provisioner password is typed by its holder for this one request and is kept nowhere. Needs the step CLI on the host of this gateway." />
        <div className="grid gap-3 sm:grid-cols-2 xl:grid-cols-3">
          <label className="min-w-0 text-xs text-muted">Certificate name<input required value={token.name} onChange={set('name')} placeholder="north-edge" className={`${field} w-full`} /></label>
          <label className="min-w-0 text-xs text-muted">Root fingerprint (sha256)<input required value={token.fingerprint} onChange={set('fingerprint')} className={`${field} w-full font-mono`} /></label>
          <label className="min-w-0 text-xs text-muted">Extra names (optional, comma separated)<input value={token.sans} onChange={set('sans')} placeholder="192.168.1.5,router.example" className={`${field} w-full`} /></label>
          <label className="min-w-0 text-xs text-muted">CA URL (empty = this gateway's)<input value={token.ca_url} onChange={set('ca_url')} placeholder="https://ca1.example.org:9000" className={`${field} w-full`} /></label>
          <label className="min-w-0 text-xs text-muted">Provisioner (optional)<input value={token.provisioner} onChange={set('provisioner')} className={`${field} w-full`} /></label>
          <label className="min-w-0 text-xs text-muted">Provisioner password<input required type="password" autoComplete="off" value={token.password} onChange={set('password')} className={`${field} w-full`} /></label>
        </div>
        <Button variant="primary" type="submit" disabled={busy}>{busy ? 'Working…' : 'Make token'}</Button>
        {made && (
          <div className="rounded-md border border-amber-300 bg-amber-50 p-3 text-xs dark:border-amber-500/40 dark:bg-amber-500/10">
            Token for <b>{made.name}</b>, shown once. Give it to that machine now:
            <textarea aria-label="Certificate token" readOnly rows={3} value={made.token} onFocus={e => e.target.select()} className={`${field} w-full font-mono`} />
          </div>
        )}
      </form>
    </Card>
  )
}
