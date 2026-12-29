import { useEffect, useRef, useState } from 'react'
import { LoadView } from '@/components/ui/load-view'
import { useLoad } from '@/hooks/useLoad'
import { useConfirm } from '@/hooks/useConfirm'
import { Button } from '@/components/ui/button'
import { TableWrap } from '@/components/ui/table'
import { Card } from '@/components/ui/card'
import { Help } from '@/components/ui/field'
import { apiJson, putLoaded } from '@/lib/api'
import { notify } from '@/lib/notify'
import { useAuth } from '@/store/auth'

interface Member { name: string; url: string }
interface Sync {
  me: string; members: Member[]; loaded_version: string; version: number; origin: string; errors: string[]; joining?: boolean
  last: Record<string, { at: number; ok: boolean; version?: number; origin?: string; error?: string; note?: string }>
  overridden: { at: number; by: string; version: number; sections: string[] }[]
}

const field = 'mt-1 block rounded-md border border-zinc-300 bg-white px-2 py-1 text-sm dark:border-white/15 dark:bg-hud-2'

// Several gateways managed as one. They are equals: edit on any of them, the change gets the next version number and the others adopt it within a
// minute or two. Shared: this list, Edge routers, Partners, Shared keys, the fleet intent, release rules, release signers, the TAK server rows,
// the local console accounts. Local to each gateway: its certificate, Trusted peers, Gateway peers, Upstream limits, every secret, the SitaWare rows,
// sessions and single sign-on accounts. The first list on a gateway says whether it joins a group (takes the group's settings) or starts one.
export function GatewaySyncCard() {
  const superadmin = useAuth(state => state.role) === 'superadmin'
  const { load, reload } = useLoad(() => apiJson<Sync>('/api/gateway-sync'), { every: 15000, quiet: true })
  const data = load.data
  const [text, setText] = useState('')
  const seeded = useRef(false)          // the list is filled once, and again after a save: a poll never overwrites typing
  const filled = useRef('')             // the version of the list in the box: a later poll does not move it
  const [join, setJoin] = useState<boolean | null>(null)
  const [dialog, ask] = useConfirm()

  useEffect(() => {
    if (!load.data || seeded.current) return
    seeded.current = true
    filled.current = load.data.loaded_version
    setText(load.data.members.map(m => `${m.name}=${m.url}`).join('\n'))
  }, [load.data])

  async function save(event: React.FormEvent) {
    event.preventDefault()
    const members: Member[] = []
    for (const line of text.split('\n').map(l => l.trim()).filter(Boolean)) {
      const at = line.indexOf('=')
      if (at < 1) { notify.error(`Not name=https://address: ${line}`); return }
      members.push({ name: line.slice(0, at).trim(), url: line.slice(at + 1).trim() })
    }
    const first = !data?.members.length && members.length > 0
    if (first && join === null) { notify.error('Choose whether this gateway joins an existing group or starts one'); return }
    const version = filled.current
    const what = first && join ? ' This gateway JOINS: its own settings and console accounts are replaced by the group\'s, so you will log in here with the group\'s accounts.' : ''
    ask({
      title: `Save ${members.length} gateway(s)?`, label: 'Save', danger: first && join === true,
      body: <p>Every listed gateway will share Edge routers, Partners, Shared keys, the fleet intent, release rules, release signers, the TAK rows and the console accounts with this one.{what}</p>,
      run: async () => {
        await putLoaded('/api/gateway-sync/members', first ? { members, join } : { members }, version)
        notify.success('Gateways saved'); seeded.current = false; void reload()
      },
    })
  }

  if (!data) {
    return (
      <Card title="Gateways managed as one" className="mb-5">
        <LoadView load={load} onRetry={reload}>{() => null}</LoadView>
        {superadmin && <Button variant="primary" className="mt-3" disabled>Save gateways</Button>}
      </Card>
    )
  }
  return (
    <section className="relative mb-5 overflow-hidden rounded-md border border-zinc-200 bg-white p-4 dark:border-white/10 dark:bg-hud-1">
      <h3 className="flex flex-wrap items-center gap-3 text-sm font-semibold text-zinc-900 dark:text-zinc-100">
        Gateways managed as one
        <span className="text-xs font-normal text-muted">this gateway: {data.me || 'no certificate yet'} · settings version {data.version}{data.origin ? `, last changed on ${data.origin}` : ''}</span>
      </h3>
      <Help text="Edit on any gateway. The others adopt the change in a minute or two."
        more="Shared: this list, Edge routers, Partners, Shared keys, fleet intent, release rules, release signers, the TAK server rows, and the local console accounts (name, role, password hash), so one login works on every gateway. Each gateway keeps its own certificate, Trusted peers, Gateway peers, Upstream limits, the SitaWare rows, sessions, single sign-on accounts and every secret (TAK client keys, the SitaWare export URL and passwords, link credentials). Every edge router is told to connect to every gateway listed here." />
      {dialog}
      {load.error && <LoadView load={load} onRetry={reload}>{() => null}</LoadView>}
      {data.members.length > 0 && (
        <TableWrap label="Members" className="mt-3">
        <table className="w-full min-w-[34rem] text-left text-xs">
          <thead className="text-muted"><tr><th className="py-1">Gateway</th><th>Console</th><th>Last answer</th><th>Its version</th></tr></thead>
          <tbody>
            {data.members.map(m => {
              const seen = data.last[m.name]
              const self = m.name.toLowerCase() === data.me.toLowerCase()
              return (
                <tr key={m.name} className="border-t border-zinc-100 dark:border-white/5">
                  <td className="py-1 font-mono">{m.name}{self ? ' (this one)' : ''}</td>
                  <td>{m.url}</td>
                  <td className={seen && !seen.ok ? 'text-critical' : ''}>{self ? '' : !seen ? 'not asked yet' : seen.ok ? new Date(seen.at * 1000).toLocaleTimeString() : seen.error}{seen?.note ? ` (${seen.note})` : ''}</td>
                  <td>{self ? data.version : seen?.version ?? ''}</td>
                </tr>
              )
            })}
          </tbody>
        </table>
        </TableWrap>
      )}
      {data.joining && <p className="mt-2 text-xs text-warning">Joining: waiting for a listed gateway that also lists this one to answer. Until then this gateway counts no edits of its own; its settings and accounts will be replaced by the group's.</p>}
      {data.errors.length > 0 && <p className="mt-2 text-xs text-critical">Not applied here: {data.errors.join('; ')}</p>}
      {data.overridden.length > 0 && (
        <p className="mt-2 text-xs text-warning">
          A change made on this gateway was replaced by a newer one: {data.overridden.map(o => `${new Date(o.at * 1000).toLocaleString()} by ${o.by} (version ${o.version}: ${o.sections.join(', ')})`).join('; ')}. Make it again if it is still wanted.
        </p>
      )}
      {superadmin && (
        <form onSubmit={save} className="mt-3 space-y-2">
          <label className="block text-xs text-muted">
            Gateways, one per line: certificate name = console address. List this gateway too. To add a gateway: add it here on any existing one, and on the new one enter at least one existing gateway.
            <textarea value={text} onChange={e => setText(e.target.value)} rows={3} placeholder={'gateway1=https://gateway1.example.org\ngateway2=https://gateway2.example.org'} className={`${field} w-full font-mono`} />
          </label>
          {data.members.length === 0 && (
            <fieldset className="space-y-1 text-xs text-zinc-700 dark:text-zinc-300">
              <legend className="text-muted">First list on this gateway:</legend>
              <label className="flex min-h-6 items-center gap-2"><input type="radio" name="join" checked={join === true} onChange={() => setJoin(true)} /> Join an existing group: take its settings and console accounts (this gateway's own are replaced)</label>
              <label className="flex min-h-6 items-center gap-2"><input type="radio" name="join" checked={join === false} onChange={() => setJoin(false)} /> Start a new group: this gateway's settings and accounts are the group's</label>
            </fieldset>
          )}
          <Button variant="primary" type="submit">Save gateways</Button>
        </form>
      )}
    </section>
  )
}
