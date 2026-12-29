import { Button } from '@/components/ui/button'
import { Card } from '@/components/ui/card'
import { Help } from '@/components/ui/field'
import { clockTime, LoadView } from '@/components/ui/load-view'
import { TableWrap } from '@/components/ui/table'
import { StatusPill } from '@/components/StatusPill'
import { useLoad } from '@/hooks/useLoad'
import { useState } from 'react'
import { CircleStop, Play, RotateCw } from 'lucide-react'
import { apiJson, errorMessage } from '@/lib/api'
import { countText } from '@/lib/count'
import { fetchTopology } from '@/lib/topology'
import { notify } from '@/lib/notify'
import { useAuth } from '@/store/auth'

type Action = 'status' | 'logs' | 'restart' | 'restart_pod' | 'config' | 'exec' | 'update' | 'os_update' | 'reboot'
const ACTION_LABELS: Record<Action, string> = {
  status: 'Read status', logs: 'Read logs', restart: 'Restart one service', restart_pod: 'Restart the container', config: 'Change settings',
  exec: 'Run a shell command', update: 'Update to a release', os_update: 'Patch the operating system', reboot: 'Reboot the device',
}
const CHANGES: Action[] = ['restart', 'restart_pod', 'config', 'exec', 'update', 'os_update', 'reboot']

interface Entry { state: string; attempts: number; answer: Record<string, unknown> | null; note?: string; verify?: string }
interface JobSummary { id: string; action: string; status: string; created_at: string; counts: Record<string, number>; note: string }
interface JobDetail extends JobSummary { state: { targets: Record<string, Entry>; batch_size: number; max_fail_pct: number } }

function tone(state: string): 'ok' | 'warn' | 'bad' | 'neutral' {
  if (state === 'ok' || state === 'done') return 'ok'
  if (state === 'failed' || state === 'refused' || state === 'halted') return 'bad'
  if (state === 'offline' || state === 'sending' || state === 'verifying' || state === 'running' || state === 'unknown' || state === 'stopped') return 'warn'
  return 'neutral'
}

// One command to many edge routers, in batches: the rollout stops by itself when too many routers that answered failed or refused.
// After update, os_update, restart and reboot the fleet asks each router's status until it confirms (service running, version reached, uptime reset) and only then moves on, so a bad rollout stops at the first batch.
// A router that does not answer is "offline" (normal at the edge); status, logs and config are tried again, the others are not (the command may have run).
export function FleetCommands() {
  const superadmin = useAuth(state => state.role) === 'superadmin'
  const [open, setOpen] = useState<string | null>(null)
  const [action, setAction] = useState<Action>('status')
  const [targets, setTargets] = useState('')
  const [service, setService] = useState('edge-udp-ingress')
  const [lines, setLines] = useState('100')
  const [shell, setShell] = useState('')
  const [tag, setTag] = useState('')
  const [rollback, setRollback] = useState(false)
  const [settings, setSettings] = useState('')
  const [batch, setBatch] = useState('5')
  const [maxFail, setMaxFail] = useState('20')
  const [confirm, setConfirm] = useState('')
  const [busy, setBusy] = useState(false)

  const names = targets.split('\n').map(t => t.trim()).filter(Boolean)

  const { load: polled, reload: loadJobs } = useLoad(async () => (await apiJson<{ jobs: JobSummary[] }>('/api/fleet/jobs')).jobs, { every: 3000 })
  const jobs = polled.data
  const detailLoad = useLoad(async () => open ? apiJson<JobDetail>(`/api/fleet/jobs/${open}`) : null, { every: 3000, key: open ?? '', quiet: true })

  async function fromTopology() {
    try {
      const nodes = (await fetchTopology()).nodes.filter(n => n.layer === 'edge' && n.namespace && !n.pending)
      setTargets(nodes.map(n => n.namespace).join('\n'))
    } catch (error) { notify.error(errorMessage(error)) }
  }

  function args(): Record<string, unknown> | null {
    if (action === 'restart') return { service }
    if (action === 'logs') return { service, lines: Number(lines) }
    if (action === 'exec') return { shell, timeout_s: 60 }
    if (action === 'update') return rollback ? { rollback: true } : { to: tag }
    if (action === 'config') {
      const set: Record<string, string> = {}
      for (const line of settings.split('\n').map(l => l.trim()).filter(l => l && !l.startsWith('#'))) {
        const at = line.indexOf('=')
        if (at < 1) { notify.error(`Not KEY=VALUE: ${line}`); return null }
        set[line.slice(0, at).trim()] = line.slice(at + 1).trim()
      }
      return { set }
    }
    return {}
  }

  async function start(event: React.FormEvent) {
    event.preventDefault()
    const body = args()
    if (!body) return
    setBusy(true)
    try {
      const made = await apiJson<{ id: string }>('/api/fleet/jobs', {
        method: 'POST', headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ action, args: body, targets: names, batch_size: Number(batch), max_fail_pct: Number(maxFail), confirm: CHANGES.includes(action) ? Number(confirm) : null }),
      })
      setConfirm('')
      setOpen(made.id)
      await loadJobs()
    } catch (error) { notify.error(errorMessage(error)) } finally { setBusy(false) }
  }

  async function stop(id: string) {
    try { await apiJson(`/api/fleet/jobs/${id}/stop`, { method: 'POST' }); notify.info('Stop requested: the batch in progress finishes first') } catch (error) { notify.error(errorMessage(error)) }
  }

  const field = 'mt-1 block rounded-md border border-zinc-200 bg-transparent px-3 py-2 font-mono text-sm dark:border-white/10'

  return (
    <>
        {superadmin && (
          <Card title="Many routers" description="One command to many routers, a few at a time.">
          <form onSubmit={start} aria-label="Many routers" className="space-y-3">
            <Help more="The job stops by itself when too many routers that answered failed or refused. Every result is audited." />
            <div className="flex flex-wrap items-end gap-3">
              <label className="text-xs text-muted">Action
                <select value={action} onChange={e => setAction(e.target.value as Action)} className={field}>
                  {(Object.keys(ACTION_LABELS) as Action[]).map(a => <option key={a} value={a}>{ACTION_LABELS[a]}</option>)}
                </select>
              </label>
              {(action === 'restart' || action === 'logs') && <label className="text-xs text-muted">Service<input value={service} onChange={e => setService(e.target.value)} className={`${field} w-44`} /></label>}
              {action === 'logs' && <label className="text-xs text-muted">Lines<input value={lines} onChange={e => setLines(e.target.value)} className={`${field} w-20`} /></label>}
              {action === 'exec' && <label className="min-w-64 flex-1 text-xs text-muted">Shell command<input value={shell} onChange={e => setShell(e.target.value)} required className={`${field} w-full`} /></label>}
              {action === 'update' && (<>
                <label className="text-xs text-muted">Release tag<input value={tag} onChange={e => setTag(e.target.value)} disabled={rollback} placeholder="v1.0.0" className={`${field} w-36 disabled:opacity-40`} /></label>
                <label className="flex min-h-6 items-center gap-2 pb-2 text-xs text-muted"><input type="checkbox" checked={rollback} onChange={e => setRollback(e.target.checked)} /> roll back instead</label>
              </>)}
              <label className="text-xs text-muted">At once<input value={batch} onChange={e => setBatch(e.target.value)} className={`${field} w-16`} /></label>
              <label className="text-xs text-muted">Stop above, % failed<input value={maxFail} onChange={e => setMaxFail(e.target.value)} className={`${field} w-20`} /></label>
            </div>
            {action === 'config' && <textarea aria-label="Settings, one KEY=VALUE per line" value={settings} onChange={e => setSettings(e.target.value)} rows={2} placeholder={'EDGE_BUFFER_SAMPLES=500'} className={`${field} w-full`} />}
            <div>
              <div className="flex flex-wrap items-center justify-between gap-x-3 text-xs text-muted">
                <span>Edge routers, one namespace per line ({names.length})</span>
                <button type="button" onClick={fromTopology} className="min-h-6 text-link hover:underline">Load the edge routers from the topology</button>
              </div>
              <textarea aria-label="Edge routers, one namespace per line" value={targets} onChange={e => setTargets(e.target.value)} rows={4} required placeholder="XX/UNIT/SITE-A-01-EDGE" className={`${field} w-full`} />
            </div>
            <div className="flex flex-wrap items-end gap-3">
              {CHANGES.includes(action) && (
                <label className="text-xs text-muted">This changes {names.length} router(s). Type {names.length} to confirm
                  <input value={confirm} onChange={e => setConfirm(e.target.value)} className={`${field} w-24`} />
                </label>
              )}
              <button type="submit" disabled={busy || names.length === 0 || (CHANGES.includes(action) && confirm !== String(names.length))}
                className="flex items-center gap-2 rounded-md bg-accent-fill px-4 py-2 text-sm text-accent-text hover:bg-accent-fill-hover disabled:opacity-40"><Play size={14} /> Start</button>
            </div>
          </form>
          </Card>
        )}

        <Card title="Fleet jobs" flush description={jobs ? countText(jobs.length, 'jobs') : undefined}
          action={<Button size="sm" onClick={() => void loadJobs()}><RotateCw size={14} /> Refresh</Button>}>
        {polled.error && <p role="alert" className="px-4 py-2 text-xs text-warning">{polled.updatedAt ? `Not updated since ${clockTime(polled.updatedAt)}. ` : ''}{polled.error}</p>}
        <TableWrap label="Fleet jobs">
          <div className="min-w-[40rem]">
          <div className="grid grid-cols-[8rem_6rem_7rem_1fr_6rem] gap-3 border-b border-zinc-200 px-4 py-3 text-[10px] uppercase text-muted dark:border-white/10"><span>Started</span><span>Action</span><span>Status</span><span>Routers</span><span /></div>
          {jobs === null ? (polled.error ? <div className="p-4"><Button size="sm" onClick={() => void loadJobs()}>Retry</Button></div> : <p className="p-5 text-sm text-muted">Loading…</p>) : jobs.length === 0 ? <p className="p-5 text-sm text-muted">No fleet job has been started.</p> : jobs.map(job => (
            <div key={job.id} className="relative">
              <button onClick={() => setOpen(open === job.id ? null : job.id)} aria-expanded={open === job.id}
                className="grid w-full grid-cols-[8rem_6rem_7rem_1fr_6rem] items-center gap-3 border-b border-zinc-100 px-4 py-3 text-left text-xs hover:bg-zinc-50 dark:border-white/5 dark:hover:bg-white/5">
                <span className="text-muted">{new Date(job.created_at).toLocaleString()}</span>
                <span className="font-mono">{job.action}</span>
                <span><StatusPill text={job.status} tone={tone(job.status)} /></span>
                <span className="font-mono text-muted">{Object.entries(job.counts).map(([k, v]) => `${v} ${k}`).join(' · ')}{job.note ? ` — ${job.note}` : ''}</span>
                <span />
              </button>
              {superadmin && job.status === 'running' && (
                <Button size="sm" variant="danger" className="absolute right-3 top-2" onClick={() => stop(job.id)}><CircleStop size={13} /> Stop</Button>
              )}
              {open === job.id && (
                <div className="border-b border-zinc-100 bg-zinc-50/50 px-4 py-3 dark:border-white/5 dark:bg-white/[0.02]">
                  <LoadView load={detailLoad.load} onRetry={detailLoad.reload}>{detail => detail && <>{Object.entries(detail.state.targets).map(([name, entry]) => (
                    <div key={name} className="grid grid-cols-[minmax(12rem,1fr)_7rem_4rem_2fr] gap-3 py-1 text-xs">
                      <span className="truncate font-mono">{name}</span>
                      <span><StatusPill text={entry.state} tone={tone(entry.state)} /></span>
                      <span className="text-muted">×{entry.attempts}</span>
                      <span className="truncate font-mono text-muted" title={entry.verify ?? JSON.stringify(entry.answer)}>{entry.verify ?? (entry.answer ? JSON.stringify(entry.answer).slice(0, 160) : entry.note ?? '')}</span>
                    </div>
                  ))}</>}</LoadView>
                </div>
              )}
            </div>
          ))}
          </div>
        </TableWrap>
        </Card>
    </>
  )
}
