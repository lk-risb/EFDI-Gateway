import { useEffect, useRef, useState } from 'react'
import { LoadView } from '@/components/ui/load-view'
import { useLoad } from '@/hooks/useLoad'
import { useConfirm } from '@/hooks/useConfirm'
import { Button } from '@/components/ui/button'
import { Card } from '@/components/ui/card'
import { Help } from '@/components/ui/field'
import { apiJson, putLoaded } from '@/lib/api'
import { notify } from '@/lib/notify'
import { useAuth } from '@/store/auth'
import { StatusPill } from '@/components/StatusPill'

interface Intent { version: number; settings: Record<string, string>; release: string | null; canaries: string[]; wave_pct: number; min_confirm_pct: number; state: string; note: string; loaded_version: string }

const tone = (s: string): 'ok' | 'warn' | 'bad' | 'neutral' => s === 'complete' || s === 'open' ? 'ok' : s === 'rolling' ? 'warn' : s === 'halted' ? 'bad' : 'neutral'

// The intent routers PULL (every few minutes, each at its own time): settings for every router at once, and optionally a release that goes to the canary
// routers first. The other routers are offered the release only after every canary reports it and is ok. If a router fails, the rollout halts and that router
// is told to roll back. After the canaries the others are admitted in waves (a share of the routers each, the next wave only when the earlier ones are ok); saving a new intent starts again. Nothing is pushed: the Routers table shows which version each router has applied.
export function FleetIntentCard() {
  const superadmin = useAuth(state => state.role) === 'superadmin'
  const intentLoad = useLoad(() => apiJson<Intent>('/api/fleet/intent'), { every: 10000, quiet: true })
  const intent = intentLoad.load.data
  const [release, setRelease] = useState('')
  const [canaries, setCanaries] = useState('')
  const [wavePct, setWavePct] = useState(10)
  const [minConfirm, setMinConfirm] = useState(50)
  const [settings, setSettings] = useState('')
  const seeded = useRef(false)          // the form is filled once: a poll never overwrites typing
  const filled = useRef('')             // the version of what the form was filled with: a later poll does not move it
  const [dialog, ask] = useConfirm()

  useEffect(() => {
    const data = intentLoad.load.data
    if (!data || seeded.current) return
    seeded.current = true
    filled.current = data.loaded_version
    setRelease(data.release ?? ''); setCanaries(data.canaries.join('\n')); setWavePct(data.wave_pct ?? 10); setMinConfirm(data.min_confirm_pct ?? 50)
    setSettings(Object.entries(data.settings).map(([k, v]) => `${k}=${v}`).join('\n'))
  }, [intentLoad.load.data])
  async function save(event: React.FormEvent) {
    event.preventDefault()
    const set: Record<string, string> = {}
    for (const line of settings.split('\n').map(l => l.trim()).filter(l => l && !l.startsWith('#'))) {
      const at = line.indexOf('=')
      if (at < 1) { notify.error(`Not KEY=VALUE: ${line}`); return }
      set[line.slice(0, at).trim()] = line.slice(at + 1).trim()
    }
    const names = canaries.split('\n').map(l => l.trim()).filter(Boolean)
    const body = { settings: set, release: release.trim() || null, canaries: names, wave_pct: wavePct, min_confirm_pct: minConfirm }
    const version = filled.current
    ask({
      title: `Publish intent version ${(intent?.version ?? 0) + 1}?`, label: 'Publish',
      body: <p>{release ? `Release ${release}: ${names.length} canary router(s) first, then waves of ${wavePct}%. ` : ''}{Object.keys(set).length} setting(s) for every router.</p>,
      run: async () => {
        await putLoaded('/api/fleet/intent', body, version)
        seeded.current = false
        await intentLoad.reload()
      },
    })
  }

  const field = 'mt-1 block rounded-md border border-zinc-200 bg-transparent px-3 py-2 font-mono text-sm dark:border-white/10'
  return (
    <Card title="Roll out to all edge routers" description="Settings and a release that the routers fetch by themselves."
      action={intent && <span className="flex items-center gap-2 text-xs text-muted">version {intent.version}{intent.release && <StatusPill text={intent.state} tone={tone(intent.state)} />}</span>}>
      <p className="text-sm">
        {intent?.release ? <>Release <b>{intent.release}</b>. {intent.note || (intent.state === 'rolling' ? 'Canaries first.' : '')}</> : intent ? 'No release is being rolled out.' : ''}
      </p>
      <Help more="Settings apply to every router at its next pull. The release goes to the canary routers first. The others get it in waves, only while the earlier routers are healthy. A failed router stops the rollout and is told to roll back. A new publish starts again." />
      {dialog}
      <LoadView load={intentLoad.load} onRetry={intentLoad.reload}>{() => null}</LoadView>
      {superadmin && (
        <form onSubmit={save} className="mt-3 space-y-3">
          <div className="flex flex-wrap gap-3">
            <label className="text-xs text-muted">Release tag (optional)<input value={release} onChange={e => setRelease(e.target.value)} placeholder="v1.2.0" className={`${field} w-36`} /></label>
            <label className="text-xs text-muted">Wave size, % of the other routers<input type="number" min={1} max={100} value={wavePct} onChange={e => setWavePct(Math.max(1, Math.min(100, Number(e.target.value) || 1)))} className={`${field} w-24`} /></label>
            <label className="text-xs text-muted" title="Share of the routers admitted so far that must be on the release and healthy before the next wave opens. A router that has not reported counts against it. 0 = any answer will do.">Confirmed before next wave, %<input type="number" min={0} max={100} value={minConfirm} onChange={e => setMinConfirm(Math.max(0, Math.min(100, Number(e.target.value) || 0)))} className={`${field} w-24`} /></label>
            <label className="min-w-[min(100%,16rem)] flex-1 text-xs text-muted">Canary routers, one namespace per line (they get the release first)
              <textarea value={canaries} onChange={e => setCanaries(e.target.value)} rows={2} className={`${field} w-full`} />
            </label>
            <label className="min-w-[min(100%,16rem)] flex-1 text-xs text-muted">Settings for every router, KEY=VALUE per line
              <textarea value={settings} onChange={e => setSettings(e.target.value)} rows={2} placeholder="EDGE_BUFFER_SAMPLES=500" className={`${field} w-full`} />
            </label>
          </div>
          <Button variant="primary" type="submit" disabled={!intentLoad.load.updatedAt}>Publish intent</Button>
        </form>
      )}
    </Card>
  )
}
