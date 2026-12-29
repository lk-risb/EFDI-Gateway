import {useEffect, useState} from 'react'
import {Button} from '@/components/ui/button'
import {Dialog} from '@/components/ui/dialog'
import {LoadView} from '@/components/ui/load-view'
import {TableWrap} from '@/components/ui/table'
import {useLoad} from '@/hooks/useLoad'
import {CalendarClock, Scissors, SearchCheck} from 'lucide-react'
import {apiJson, errorMessage} from '@/lib/api'
import {notify} from '@/lib/notify'
import {useAuth} from '@/store/auth'
import {Card, CardHeader} from '@/components/ui/card'

// Tools around this gateway's access list (api/access_tools.py): why a key is allowed or denied, a reason and an end date for each
// exception, and "cut now" for one partner or edge router. The widening/narrowing summary of a change is shown by the Router settings page itself.
const input = 'block w-full rounded-md border border-zinc-300 bg-zinc-100 px-2 py-1.5 font-mono text-xs dark:border-white/10 dark:bg-white/5'
const button = 'rounded-md border border-zinc-300 px-3 py-1.5 text-xs disabled:opacity-40 dark:border-white/10'

type WhyRow = { message: string; flow: string; decision: string; because: { rule: string; permission: string }[]; default: string }

export function WhyBlocked() {
  const [cert, setCert] = useState('')
  const [key, setKey] = useState('')
  const [link, setLink] = useState('tls')
  const [rows, setRows] = useState<WhyRow[] | null>(null)
  const [note, setNote] = useState('')
  const ask = async () => {
    try {
      const r = await apiJson<{ rows: WhyRow[]; note: string }>('/api/config/why', {
        method: 'POST', headers: {'Content-Type': 'application/json'}, body: JSON.stringify({cert_name: cert.trim(), key: key.trim(), link})})
      setRows(r.rows); setNote(r.note)
    } catch (e) { notify.error(errorMessage(e)) }
  }
  return (
    <Card className="p-5">
      <CardHeader title={<><SearchCheck size={16} className="text-link" /> Why is this key allowed or blocked</>} />
      <p className="mt-2 text-xs text-muted">
        Give a certificate name and a key; this reads the access list that is running now and says what it decides and which rule decides it.
        <span className="font-mono"> ingress</span> is data coming into this router from that peer, <span className="font-mono">egress</span> is data this router
        sends to it. A deny always wins over an allow; with no matching rule the default applies.
      </p>
      <div className="mt-3 flex flex-wrap items-end gap-2">
        <label className="grow space-y-1 text-xs"><span>Certificate name</span>
          <input className={input} value={cert} onChange={e => setCert(e.target.value)} placeholder="zenoh1.nb.example.org" autoComplete="off" /></label>
        <label className="grow space-y-1 text-xs"><span>Key</span>
          <input className={input} value={key} onChange={e => setKey(e.target.value)} placeholder="xx/org/unit/gateway4/raw/asterix/cat48" autoComplete="off" /></label>
        <label className="space-y-1 text-xs"><span>Link</span>
          <select className={input} value={link} onChange={e => setLink(e.target.value)}><option>tls</option><option>quic</option><option>tcp</option></select></label>
        <button className={button} disabled={!cert.trim() || !key.trim()} onClick={ask}>Check</button>
      </div>
      {rows && (
        <TableWrap label="Access decision" className="mt-3">
        <table className="w-full min-w-[28rem] text-left text-xs">
          <thead className="text-muted"><tr><th className="py-1">Message</th><th>Direction</th><th>Decision</th><th>Decided by</th></tr></thead>
          <tbody>
            {rows.map(r => (
              <tr key={r.message + r.flow} className="border-t border-zinc-200 dark:border-white/10">
                <td className="py-1 font-mono">{r.message}</td><td className="font-mono">{r.flow}</td>
                <td className={r.decision === 'allow' ? 'text-nominal' : 'text-critical'}>{r.decision}</td>
                <td className="font-mono">{r.because.length ? r.because.map(b => b.rule).join(', ') : `no rule: default ${r.default}`}</td>
              </tr>
            ))}
          </tbody>
        </table>
        </TableWrap>
      )}
      {note && <p className="mt-2 text-[11px] text-muted">{note}</p>}
    </Card>
  )
}

type Exc = { kind: string; name: string; what: string; reason: string; until: string; by: string; state: string }
const KIND_LABEL: Record<string, string> = {partner: 'Partner', upstream: 'Upstream limit', release: 'Release rule'}

/** `onDue` hears how many exceptions lack a reason or are past their date, for the tab that holds them. */
export function ExceptionNotes({ onDue }: { onDue?: (count: number) => void }) {
  const canWrite = useAuth(s => s.role) === 'superadmin'
  const [showAll, setShowAll] = useState(false)
  const [draft, setDraft] = useState<Record<string, { reason: string; until: string }>>({})
  const { load, reload } = useLoad(async () => (await apiJson<{ rows: Exc[] }>('/api/config/exceptions')).rows)
  const due = load.data?.filter(r => r.state !== 'ok').length ?? 0
  useEffect(() => { onDue?.(due) }, [due, onDue])
  const save = async (r: Exc) => {
    const d = draft[r.kind + r.name] ?? {reason: r.reason, until: r.until}
    try {
      await apiJson('/api/config/exceptions', {method: 'PUT', headers: {'Content-Type': 'application/json'}, body: JSON.stringify({kind: r.kind, name: r.name, ...d})})
      setDraft(({[r.kind + r.name]: _, ...rest}) => rest)
      await reload()
    } catch (e) { notify.error(errorMessage(e)) }
  }
  const tone = (s: string) => s === 'ok' ? 'text-nominal' : s === 'lapsed' ? 'text-critical' : 'text-warning'
  return (
    <Card className="p-5">
      <CardHeader title={<><CalendarClock size={16} className="text-link" /> Exceptions: reason and end date</>} />
      <p className="mt-2 text-xs text-muted">
        Every partner, upstream limit and release rule is a standing exception. Write down why it exists and until when. Nothing is enforced: a missing
        reason or a passed end date is a warning when the config is validated or applied. Changes are written to the audit log.
      </p>
      <LoadView load={load} onRetry={() => void reload()} isEmpty={rows => rows.length === 0} empty="No exceptions.">{rows => {
      const due = rows.filter(r => r.state !== 'ok')
      return (<>
      {due.length === 0 && !showAll && <p className="mt-3 text-xs text-muted">Every exception has a reason and a date that has not passed.</p>}
      <ul className="mt-3 space-y-2">
        {(showAll ? rows : due).map(r => {
          const id = r.kind + r.name
          const d = draft[id] ?? {reason: r.reason, until: r.until}
          return (
            <li key={id} className="rounded-md border border-zinc-200 p-2 text-xs dark:border-white/10">
              <div className="flex flex-wrap items-center gap-2">
                <span className="rounded bg-zinc-200 px-1.5 dark:bg-white/10">{KIND_LABEL[r.kind] ?? r.kind}</span>
                <span className="font-mono">{r.name}</span><span className="text-muted">{r.what}</span>
                <span className={`ml-auto ${tone(r.state)}`}>{r.state === 'missing' ? 'no reason recorded' : r.state === 'lapsed' ? 'end date passed' : 'ok'}</span>
              </div>
              <div className="mt-2 flex flex-wrap items-end gap-2">
                <input className={`${input} !w-auto min-w-48 grow`} disabled={!canWrite} aria-label={`Reason for ${r.name}`} placeholder="Why does this exist?" maxLength={300} autoComplete="off"
                       value={d.reason} onChange={e => setDraft({...draft, [id]: {...d, reason: e.target.value}})} />
                <input type="date" aria-label={`End date for ${r.name}`} className={`${input} !w-40`} disabled={!canWrite} value={d.until} onChange={e => setDraft({...draft, [id]: {...d, until: e.target.value}})} />
                {canWrite && <button className={button} disabled={!draft[id]} onClick={() => save(r)}>Save</button>}
              </div>
            </li>
          )
        })}
      </ul>
      {rows.length > due.length && <Button variant="link" size="sm" className="mt-2" aria-expanded={showAll} onClick={() => setShowAll(v => !v)}>{showAll ? 'Show only the ones to fix' : `Show all ${rows.length}`}</Button>}
      </>)
      }}</LoadView>
    </Card>
  )
}

export type CutApply = { status: string; loaded_version?: string; replaced_version?: string }

export function CutNow({ onCut, blocked }: { onCut?: (kind: string, name: string, apply: CutApply) => void; blocked?: string }) {
  const canWrite = useAuth(s => s.role) === 'superadmin'
  const [kind, setKind] = useState('partner')
  const [name, setName] = useState('')
  const [reason, setReason] = useState('')
  const [confirm, setConfirm] = useState('')
  const [busy, setBusy] = useState(false)
  const [open, setOpen] = useState(false)
  const [error, setError] = useState('')
  if (!canWrite) return null
  const ready = name.trim() && reason.trim().length >= 5 && confirm === `CUT ${name.trim()}`
  const go = async () => {
    setBusy(true)
    setError('')
    try {
      const r = await apiJson<{ cut: string; register_revoked: boolean; apply: CutApply }>('/api/config/cut', {
        method: 'POST', headers: {'Content-Type': 'application/json'}, body: JSON.stringify({kind, name: name.trim(), reason: reason.trim(), confirm})})
      notify.success(`${r.cut} cut (${r.apply.status})${r.register_revoked ? ', register entry revoked' : ''}`)
      onCut?.(kind, name.trim(), r.apply)
      setName(''); setReason(''); setConfirm('')
      setOpen(false)
    } catch (e) { setError(errorMessage(e)) } finally { setBusy(false) }     // a toast behind a modal cannot be reached
  }
  return (<>
    {blocked && <span id="cut-blocked" className="text-xs text-warning">{blocked}</span>}
    <Button variant="danger" disabled={!!blocked} aria-describedby={blocked ? 'cut-blocked' : undefined} onClick={() => { setError(''); setConfirm(''); setOpen(true) }}><Scissors size={14} /> Cut a router…</Button>
    {open && (
    <Dialog title="Cut a partner or edge router now" onClose={() => setOpen(false)}>
      <p className="text-xs text-muted">
        Takes one name off the Partners or Edge routers list and applies the config right away (with the usual validation and roll-back), and writes the
        reason to the audit log. An edge router&apos;s register entry is also revoked, and that is final. Its certificate stays valid until it lapses: revoking it is a separate step on the CA.
      </p>
      <div className="mt-3 flex flex-wrap items-end gap-2">
        <label className="space-y-1 text-xs"><span>What</span>
          <select className={input} value={kind} onChange={e => setKind(e.target.value)}><option value="partner">Partner</option><option value="edge">Edge router</option></select></label>
        <label className="grow space-y-1 text-xs"><span>Certificate name</span>
          <input className={input} value={name} onChange={e => setName(e.target.value)} autoComplete="off" /></label>
        <label className="grow space-y-1 text-xs"><span>Why (kept in the audit log)</span>
          <input className={input} value={reason} onChange={e => setReason(e.target.value)} maxLength={300} autoComplete="off" /></label>
        <label className="space-y-1 text-xs"><span>Type CUT {name.trim() || '<name>'} to confirm</span>
          <input className={input} value={confirm} onChange={e => setConfirm(e.target.value)} autoComplete="off" /></label>
        <button className={`${button} border-red-500/50 text-critical`} disabled={!ready || busy} onClick={go}>Cut now</button>
      </div>
      {error && <p role="alert" className="mt-3 text-sm text-critical">{error}</p>}
    </Dialog>
    )}
  </>)
}
