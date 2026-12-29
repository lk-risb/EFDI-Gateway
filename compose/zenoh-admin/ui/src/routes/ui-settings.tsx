import {createFileRoute, redirect} from '@tanstack/react-router'
import {useEffect, useRef, useState} from 'react'
import {Layout} from '@/components/Layout'
import {PageHeader} from '@/components/PageHeader'
import {useAuth} from '@/store/auth'
import {useTheme} from '@/store/theme'
import {useUiSettings} from '@/store/ui'
import {useBranding} from '@/store/branding'
import {notify} from '@/lib/notify'
import {readabilityWarning} from '@/lib/contrast'
import {Button} from '@/components/ui/button'
import {Card} from '@/components/ui/card'
import {Toggle} from '@/components/ui/toggle'
import {errorMessage} from '@/lib/api'
import {Building2, ImagePlus, MonitorCog, Palette, Settings2, Sparkles, TimerReset, Type, Upload} from 'lucide-react'

export const Route = createFileRoute('/ui-settings')({
  beforeLoad: () => {
    const { token, role } = useAuth.getState()
    if (!token) throw redirect({ to: '/login' })
    if (role !== 'admin' && role !== 'superadmin') throw redirect({ to: '/' })
  },
  component: UiSettingsPage,
})

function ColorField({ label, value, onChange }: { label: string; value: string; onChange: (v: string) => void }) {
  return (
    <label className="flex items-center justify-between gap-3">
      <span className="text-sm text-zinc-700 dark:text-zinc-300">{label}</span>
      <span className="flex items-center gap-2">
        <span className="font-mono text-xs text-muted">{value}</span>
        <input type="color" aria-label={label} value={value} onChange={e => onChange(e.target.value)}
          className="h-8 w-10 cursor-pointer rounded-md border border-zinc-300 bg-transparent dark:border-white/10" />
      </span>
    </label>
  )
}

function BrandingCard() {
  const role = useAuth((s) => s.role)
  const isSuper = role === 'superadmin'
  const { orgName, accentFill, accentText, logoUrl, loaded, error, fetchBranding, updateBranding, uploadLogo } = useBranding()
  const [name, setName] = useState(orgName)
  const [fill, setFill] = useState(accentFill)
  const [text, setText] = useState(accentText)
  const [saving, setSaving] = useState(false)
  const fileRef = useRef<HTMLInputElement>(null)
  const warning = readabilityWarning(fill, text)
  const canSave = isSuper && loaded

  // Keep the form in sync when branding loads/changes from the server.
  useEffect(() => { setName(orgName); setFill(accentFill); setText(accentText) }, [orgName, accentFill, accentText])

  async function save() {
    setSaving(true)
    try {
      // One picker drives fill, ring and hover so the operator sets a single
      // brand colour; accent-text is a separate control for button legibility.
      await updateBranding({ org_name: name, accent_fill: fill, accent_fill_hover: fill, accent_ring: fill, accent_text: text })
      notify.success('Branding saved')
    } catch (e) { notify.error(errorMessage(e)) } finally { setSaving(false) }
  }

  async function onLogo(e: React.ChangeEvent<HTMLInputElement>) {
    const file = e.target.files?.[0]
    if (!file) return
    try { await uploadLogo(file); notify.success('Logo updated') }
    catch (err) { notify.error(errorMessage(err)) }
    finally { if (fileRef.current) fileRef.current.value = '' }
  }

  return (
    <Card title="Branding" description="Organisation name, accent colour, and logo shown across the panel." icon={<Building2 size={16} />}>
      <div className="space-y-4">
        {error && (
          <div role="alert" className="flex flex-wrap items-center gap-3 rounded-md border border-critical-border bg-critical-surface px-3 py-2 text-sm">
            <span className="min-w-0 flex-1">Branding did not load. {error}</span>
            <Button size="sm" onClick={() => void fetchBranding()}>Retry</Button>
          </div>
        )}
        <label className="space-y-1 block">
          <span className="text-sm text-zinc-700 dark:text-zinc-300">Organisation name</span>
          <input value={name} onChange={e => setName(e.target.value)} disabled={!canSave} maxLength={64}
            className="w-full rounded-md border border-zinc-300 bg-zinc-100 px-3 py-2 text-sm disabled:opacity-50 dark:border-white/10 dark:bg-hud-2" />
        </label>

        <ColorField label="Accent colour" value={fill} onChange={setFill} />
        <ColorField label="Accent text colour" value={text} onChange={setText} />
        {warning && <p role="alert" className="text-xs text-warning">{warning}</p>}

        <div className="flex items-center justify-between gap-3 rounded-md border border-zinc-200 bg-zinc-50 p-3 dark:border-white/10 dark:bg-hud-2">
          <div className="flex items-center gap-3">
            {logoUrl
              ? <img src={logoUrl} alt="logo" className="h-9 w-9 rounded-md object-contain" />
              : <div className="flex h-9 w-9 items-center justify-center rounded-md bg-zinc-200 text-muted dark:bg-white/5"><ImagePlus size={16} /></div>}
            <div>
              <p className="text-sm text-zinc-700 dark:text-zinc-300">Logo</p>
              <p className="text-xs text-muted">PNG or JPG, up to 2&nbsp;MB.</p>
            </div>
          </div>
          <input ref={fileRef} type="file" accept="image/png,image/jpeg" onChange={onLogo} className="hidden" />
          <button type="button" disabled={!canSave} onClick={() => fileRef.current?.click()}
            className="flex items-center gap-2 rounded-md border border-zinc-300 px-3 py-2 text-xs disabled:opacity-50 dark:border-white/10">
            <Upload size={13} /> Upload
          </button>
        </div>

        <div className="flex items-center justify-between pt-1">
          <p className="text-xs text-muted">{isSuper ? 'Applies to every user of this panel.' : 'A superadmin is required to change branding.'}</p>
          <button disabled={!canSave || saving} onClick={save}
            className="rounded-md bg-accent-fill px-4 py-2 text-sm text-accent-text disabled:opacity-50">
            {saving ? 'Saving…' : 'Save branding'}
          </button>
        </div>
      </div>
    </Card>
  )
}

function UiSettingsPage() {
  const theme = useTheme((s) => s.theme)
  const toggleTheme = useTheme((s) => s.toggleTheme)
  const rowAnimations = useUiSettings((s) => s.rowAnimations)
  const denseRows = useUiSettings((s) => s.denseRows)
  const refreshIntervalMs = useUiSettings((s) => s.refreshIntervalMs)
  const setRowAnimations = useUiSettings((s) => s.setRowAnimations)
  const setDenseRows = useUiSettings((s) => s.setDenseRows)
  const setRefreshIntervalMs = useUiSettings((s) => s.setRefreshIntervalMs)

  return (
    <Layout>
      <div className="p-4 sm:p-6">
        <PageHeader
          actions={(
            <button onClick={toggleTheme} className="rounded-md border border-zinc-300 px-3 py-2 text-sm dark:border-white/10">
              {theme === 'dark' ? 'Light theme' : 'Dark theme'}
            </button>
          )}
        />

        <div className="grid items-start gap-5 lg:grid-cols-2">
          <BrandingCard />

          <Card
            title="Appearance"
            description="UI-only preferences for the admin panel."
            icon={<Palette size={16} />}
          >
            <div className="space-y-4">
              <Toggle label="Row animations" help="Fade service rows in when data refreshes." checked={rowAnimations} onChange={setRowAnimations} />
              <Toggle label="Dense rows" help="Use tighter spacing in the runtime service list." checked={denseRows} onChange={setDenseRows} />
            </div>
          </Card>

          <Card
            title="Live behavior"
            description="How often the UI polls runtime state and how much motion it uses."
            icon={<TimerReset size={16} />}
          >
            <div className="space-y-4">
              <label className="space-y-1">
                <span className="flex items-center gap-2 text-sm text-zinc-700 dark:text-zinc-300">
                  <Settings2 size={14} className="text-link" />
                  Refresh interval
                </span>
                <select
                  value={refreshIntervalMs}
                  onChange={e => setRefreshIntervalMs(Number(e.target.value))}
                  className="w-full rounded-md border border-zinc-300 bg-zinc-100 px-3 py-2 text-sm dark:border-white/10 dark:bg-hud-2"
                >
                  <option value={2000}>2 seconds</option>
                  <option value={5000}>5 seconds</option>
                  <option value={10000}>10 seconds</option>
                  <option value={30000}>30 seconds</option>
                </select>
              </label>

              <div className="rounded-md border border-zinc-200 bg-zinc-50 p-3 text-xs text-zinc-600 dark:border-white/10 dark:bg-hud-2 dark:text-zinc-400">
                <div className="flex items-center gap-2">
                  <MonitorCog size={14} className="text-link" />
                  Browser settings are saved locally on this device.
                </div>
                <div className="mt-1 flex items-center gap-2">
                  <Sparkles size={14} className="text-link" />
                  Service selection and deployment config remain file-backed in the runtime page.
                </div>
                <div className="mt-1 flex items-center gap-2">
                  <Type size={14} className="text-link" />
                  Branding and theme are shared with the rest of the admin UI.
                </div>
              </div>
            </div>
          </Card>
        </div>
      </div>
    </Layout>
  )
}
