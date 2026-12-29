import {useState} from 'react'
import {LoadView} from '@/components/ui/load-view'
import {useLoad} from '@/hooks/useLoad'
import {Send, Trash2} from 'lucide-react'
import {apiJson, errorMessage, putLoaded} from '@/lib/api'
import {notify} from '@/lib/notify'
import {useAuth} from '@/store/auth'
import {Card, CardHeader} from '@/components/ui/card'

// Which C2 systems a source's tracks are drawn on (api/release_rules.py). A source with no rule goes to all of them; a rule with
// nothing ticked holds the source back. The data stays in the gateway: this only limits what the C2 layers send onward.
type Rule = { source: string; affiliation: string; to: string[] }
const AFFILIATIONS = ['friendly', 'hostile', 'neutral', 'unknown']
const same = (a: Rule, b: Rule) => a.source === b.source && a.affiliation === b.affiliation

export function ReleaseRules() {
  const role = useAuth(s => s.role)
  const canWrite = role === 'superadmin'
  const [source, setSource] = useState('')
  const [affiliation, setAffiliation] = useState('')

  const { load, reload } = useLoad(() => apiJson<{ rules: Rule[]; c2_systems: string[]; loaded_version: string }>('/api/release-rules'))
  const rules = load.data?.rules ?? []
  const systems = load.data?.c2_systems ?? []

  const save = async (next: Rule[]) => {
    try {
      await putLoaded('/api/release-rules', {rules: next}, load.data?.loaded_version)
      await reload()
    } catch (e) { notify.error(errorMessage(e)); await reload() }      // a refused save: show what is there now
  }
  const toggle = (r: Rule, c2: string) =>
    save(rules.map(x => same(x, r) ? {...x, to: x.to.includes(c2) ? x.to.filter(t => t !== c2) : [...x.to, c2]} : x))
  const valid = /^[A-Za-z0-9:._-]{1,120}$/.test(source) && !rules.some(r => r.source === source && r.affiliation === affiliation)

  return (
    <Card className="p-5">
      <CardHeader title={<><Send size={16} className="text-link" /> Onward release (C2)</>} />
      <p className="mt-2 text-xs text-muted">
        Choose which C2 systems a source&apos;s tracks are sent to. A source is the start of a track&apos;s source label
        (for example <span className="font-mono">ingest:json:lt</span>; <span className="font-mono">ingest:</span> covers every ingest feed);
        the longest match wins, and a rule for one affiliation beats the rule for the whole source. A source with no rule goes to every C2 system. Nothing ticked holds the source back. This limits what the
        gateway forwards to C2; it does not change who may read or write the data in the router. Changes are written to the audit log.
      </p>
      <p className="mt-2 text-xs text-muted">A change on this tab is saved at once.</p>
      <LoadView load={load} onRetry={() => void reload()}>{() => (<>
      <ul className="mt-3 space-y-2">
        {rules.length === 0 && <li className="text-xs text-muted">No rules. Every source goes to every C2 system.</li>}
        {rules.map(r => (
          <li key={`${r.source}|${r.affiliation}`} className="flex flex-wrap items-center gap-3 rounded-md border border-zinc-200 p-2 text-xs dark:border-white/10">
            <span className="font-mono">{r.source}</span>
            {r.affiliation && <span className="rounded bg-zinc-200 px-1.5 dark:bg-white/10">{r.affiliation} only</span>}
            {systems.map(c2 => (
              <label key={c2} className="flex items-center gap-1">
                <input type="checkbox" disabled={!canWrite} checked={r.to.includes(c2)} onChange={() => toggle(r, c2)} />{c2}
              </label>
            ))}
            {r.to.length === 0 && <span className="text-warning">held back</span>}
            {canWrite && <button className="ml-auto flex size-7 items-center justify-center" title="Remove rule" aria-label={`Remove rule ${r.source}`} onClick={() => save(rules.filter(x => !same(x, r)))}><Trash2 size={14} /></button>}
          </li>
        ))}
      </ul>
      {canWrite && (
        <div className="mt-3 flex flex-wrap items-end gap-2 text-xs">
          <label className="space-y-1 grow"><span>Source</span>
            <input value={source} onChange={e => setSource(e.target.value)} placeholder="ingest:json:lt"
              className="block w-full rounded-md border border-zinc-300 bg-zinc-100 px-2 py-1.5 font-mono dark:border-white/10 dark:bg-white/5" />
          </label>
          <label className="space-y-1"><span>Affiliation</span>
            <select value={affiliation} onChange={e => setAffiliation(e.target.value)}
              className="block rounded-md border border-zinc-300 bg-zinc-100 px-2 py-1.5 dark:border-white/10 dark:bg-white/5">
              <option value="">any</option>{AFFILIATIONS.map(a => <option key={a}>{a}</option>)}
            </select>
          </label>
          <button disabled={!valid} onClick={() => { void save([...rules, {source, affiliation, to: []}]); setSource(''); setAffiliation('') }}
            className="rounded-md border border-zinc-300 px-3 py-1.5 disabled:opacity-40 dark:border-white/10">Add (held back until you tick a system)</button>
        </div>
      )}
      </>)}</LoadView>
    </Card>
  )
}
