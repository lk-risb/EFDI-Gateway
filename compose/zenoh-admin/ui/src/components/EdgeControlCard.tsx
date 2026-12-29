import {useRef, useState} from 'react'
import { useConfirm } from '@/hooks/useConfirm'
import { Card } from '@/components/ui/card'
import { Field, Help, inputClass } from '@/components/ui/field'
import {RefreshCw, Send} from 'lucide-react'
import {apiJson, errorMessage} from '@/lib/api'
import {notify} from '@/lib/notify'

type Action = 'status' | 'restart' | 'restart_pod' | 'config' | 'logs' | 'exec' | 'reboot' | 'update' | 'self_destruct'

interface Answer { ok?: boolean; refused?: string; error?: string; hint?: string; restart?: string[]; applied?: Record<string, string>; [key: string]: unknown }

// Sends gateway-signed commands to one edge router (superadmin; the API audits each one).
//   status   version, clock, certificate end, disk, running services and the current values of the settings below
//   config   change the settings the edge allows (one KEY=VALUE per line); the edge refuses any other key and any bad value, as a whole
//   restart  restart one service (waits up to 150 s for the answer)
//   logs     the last lines of one service's log
//   exec     run a shell command on the router (no terminal, time limit, output cut at 16 kB)
//   update   move the router to a release tag, or back to the previous version (waits up to 16 minutes)
//   restart_pod  restart the container the router runs in (not possible outside a container)
//   reboot   reboot the DEVICE (inside a container only if the router has a host reboot path configured)
// "Apply" can restart the services the edge says need it. Addresses, ports, certificates and credentials cannot be changed this way.
export function EdgeControlCard() {
  const [target, setTarget] = useState('')
  const [action, setAction] = useState<Action>('status')
  const [service, setService] = useState('edge-udp-ingress')
  const [settings, setSettings] = useState('')
  const [lines, setLines] = useState('100')
  const [shell, setShell] = useState('')
  const [timeoutS, setTimeoutS] = useState('60')
  const [tag, setTag] = useState('')
  const [rollback, setRollback] = useState(false)
  const [restartAfter, setRestartAfter] = useState(true)
  const [busy, setBusy] = useState(false)
  const [answers, setAnswers] = useState<Answer[]>([])
  const [dialog, ask] = useConfirm()
  const wipeRef = useRef('')

  async function send(command: Action, args: Record<string, unknown>): Promise<Answer> {
    return apiJson<Answer>('/api/edge-control/send', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ target: target.trim(), action: command, args }),
    })
  }

  function parseSettings(): Record<string, string> | null {
    const out: Record<string, string> = {}
    for (const line of settings.split('\n').map(l => l.trim()).filter(l => l && !l.startsWith('#'))) {
      const at = line.indexOf('=')
      if (at < 1) { notify.error(`Not KEY=VALUE: ${line}`); return null }
      out[line.slice(0, at).trim()] = line.slice(at + 1).trim()
    }
    if (Object.keys(out).length === 0) { notify.error('Enter at least one KEY=VALUE line'); return null }
    return out
  }

  function run(event: React.FormEvent) {
    event.preventDefault()
    const set = action === 'config' ? parseSettings() : null
    if (action === 'config' && !set) return
    const go = (wipe = '') => void execute(set, wipe)   // the answer comes below the form: the question closes at once
    const question = (title: string, label: string, body?: React.ReactNode, danger = false) => ask({ title, label, body, danger, run: () => go() })
    if (action === 'restart') return question(`Restart ${service} on ${target}?`, 'Restart')
    if (action === 'reboot') return question(`Reboot the DEVICE ${target}?`, 'Reboot', <p>It will be unreachable for a few minutes.</p>, true)
    if (action === 'restart_pod') return question(`Restart the container of ${target}?`, 'Restart', <p>The router is down while it restarts.</p>)
    if (action === 'update') return question(`${rollback ? 'Roll back' : `Update to ${tag}`} on ${target}?`, rollback ? 'Roll back' : 'Update')
    if (action === 'exec') return question(`Run on ${target}?`, 'Run', <pre className="whitespace-pre-wrap break-all">{shell}</pre>)
    if (action === 'config') return question(`Change ${Object.keys(set!).join(', ')} on ${target}?`, 'Change', restartAfter ? <p>The affected services will be restarted.</p> : undefined)
    if (action === 'self_destruct') {
      wipeRef.current = ''
      return ask({
        title: `WIPE ${target}?`, label: 'Wipe', danger: true,
        body: (
          <>
            <p>Everything EFDI on that router is erased (data, configs, certificates, keys). This cannot be undone.</p>
            <Field label="Type WIPE followed by the HOSTNAME of that router" help="Status shows it. A wrong name is refused and the answer names the right one.">
              <input className={inputClass} autoComplete="off" onChange={e => { wipeRef.current = e.target.value }} />
            </Field>
          </>
        ),
        run: () => {
          if (!/^WIPE [A-Za-z0-9._-]{1,255}$/.test(wipeRef.current)) throw new Error('Type exactly: WIPE <hostname>')
          go(wipeRef.current)
        },
      })
    }
    go()
  }

  async function execute(set: Record<string, string> | null, wipe: string) {
    setBusy(true)
    setAnswers([])
    try {
      const first = await send(action,
        action === 'config' ? { set } : action === 'restart' ? { service }
          : action === 'logs' ? { service, lines: Number(lines) }
          : action === 'exec' ? { shell, timeout_s: Number(timeoutS) }
          : action === 'update' ? (rollback ? { rollback: true } : { to: tag })
          : action === 'self_destruct' ? { confirm: wipe } : {})
      const shown: Answer[] = [{ ...first, action }]
      setAnswers(shown)
      if (action === 'config' && first.ok && restartAfter) {
        for (const name of first.restart ?? []) {
          const done = await send('restart', { service: name })
          shown.push({ ...done, action: `restart ${name}` })
          setAnswers([...shown])
          if (!done.ok) break
        }
      }
    } catch (error) {
      notify.error(errorMessage(error))
    } finally {
      setBusy(false)
    }
  }

  return (
    <Card title="One router" description="A signed command to one router. Its answer shows below.">
      <Help text="Read the status first: it lists the settings the router allows." more="A settings change cannot touch addresses, ports, certificates or credentials. A shell command and an update run as the edge's service user. Every command is audited." />
      {dialog}
      <form onSubmit={run} aria-label="One router" className="mt-3 space-y-3">
        <div className="flex flex-wrap items-end gap-2">
          <label className="min-w-64 flex-1 text-xs text-muted">
            Edge namespace
            <input value={target} onChange={e => setTarget(e.target.value)} placeholder="XX/UNIT/SITE-A-EDGE" required
              className="mt-1 w-full rounded-md border border-zinc-200 bg-transparent px-3 py-2 font-mono text-sm text-zinc-800 dark:border-white/10 dark:text-zinc-100" />
          </label>
          <label className="text-xs text-muted">
            Action
            <select value={action} onChange={e => setAction(e.target.value as Action)} className="mt-1 block rounded-md border border-zinc-200 bg-transparent px-3 py-2 text-sm dark:border-white/10">
              <option value="status">Read status</option>
              <option value="config">Change settings</option>
              <option value="restart">Restart one service</option>
              <option value="restart_pod">Restart the container</option>
              <option value="logs">Read logs</option>
              <option value="exec">Run a shell command</option>
              <option value="update">Update to a release</option>
              <option value="reboot">Reboot the device</option>
              <option value="self_destruct">Wipe this router</option>
            </select>
          </label>
          {(action === 'restart' || action === 'logs') && (
            <label className="text-xs text-muted">
              Service
              <input value={service} onChange={e => setService(e.target.value)} className="mt-1 block w-44 rounded-md border border-zinc-200 bg-transparent px-3 py-2 font-mono text-sm dark:border-white/10" />
            </label>
          )}
          <button type="submit" disabled={busy || !target.trim()} className="flex items-center gap-2 rounded-md bg-accent-fill px-4 py-2 text-sm text-accent-text hover:bg-accent-fill-hover disabled:opacity-40">
            {busy ? <RefreshCw size={14} className="animate-spin" /> : <Send size={14} />} {action === 'config' ? 'Apply' : 'Send'}
          </button>
        </div>
        {action === 'logs' && (
          <label className="block text-xs text-muted">
            Lines (1-500)
            <input value={lines} onChange={e => setLines(e.target.value)} className="mt-1 block w-24 rounded-md border border-zinc-200 bg-transparent px-3 py-2 font-mono text-sm dark:border-white/10" />
          </label>
        )}
        {action === 'exec' && (
          <div className="flex flex-wrap items-end gap-2">
            <label className="min-w-64 flex-1 text-xs text-muted">
              Shell command
              <input value={shell} onChange={e => setShell(e.target.value)} placeholder="df -h" required
                className="mt-1 w-full rounded-md border border-zinc-200 bg-transparent px-3 py-2 font-mono text-sm dark:border-white/10" />
            </label>
            <label className="text-xs text-muted">
              Time limit, s (1-900)
              <input value={timeoutS} onChange={e => setTimeoutS(e.target.value)} className="mt-1 block w-24 rounded-md border border-zinc-200 bg-transparent px-3 py-2 font-mono text-sm dark:border-white/10" />
            </label>
          </div>
        )}
        {action === 'update' && (
          <div className="flex flex-wrap items-end gap-3">
            <label className="text-xs text-muted">
              Release tag
              <input value={tag} onChange={e => setTag(e.target.value)} disabled={rollback} placeholder="v1.0.0"
                className="mt-1 block w-40 rounded-md border border-zinc-200 bg-transparent px-3 py-2 font-mono text-sm disabled:opacity-40 dark:border-white/10" />
            </label>
            <label className="flex min-h-6 items-center gap-2 pb-2 text-xs text-muted">
              <input type="checkbox" checked={rollback} onChange={e => setRollback(e.target.checked)} /> Roll back to the previous version instead
            </label>
          </div>
        )}
        {action === 'config' && (
          <div>
            <label className="block text-xs text-muted">
              Settings, one KEY=VALUE per line
              <textarea value={settings} onChange={e => setSettings(e.target.value)} rows={3} placeholder={'EDGE_BUFFER_SAMPLES=500\nEDGE_TRANSLATE=1'}
                className="mt-1 w-full rounded-md border border-zinc-200 bg-transparent px-3 py-2 font-mono text-sm text-zinc-800 dark:border-white/10 dark:text-zinc-100" />
            </label>
            <label className="mt-2 flex min-h-6 items-center gap-2 text-xs text-muted">
              <input type="checkbox" checked={restartAfter} onChange={e => setRestartAfter(e.target.checked)} /> Restart the services that need it after applying
            </label>
          </div>
        )}
      </form>
      {answers.map((answer, index) => (
        <div key={index} className="mt-3">
          <p className="text-xs text-muted">{String(answer.action)} · {answer.ok ? 'ok' : answer.refused ? 'refused' : 'failed'}{answer.hint ? ` · ${answer.hint}` : ''}</p>
          <pre tabIndex={0} aria-label="Answer from the router" className="mt-1 max-h-64 overflow-auto rounded-md bg-zinc-950 p-3 font-mono text-[11px] leading-4 text-zinc-300">{JSON.stringify(answer, null, 2)}</pre>
        </div>
      ))}
    </Card>
  )
}
