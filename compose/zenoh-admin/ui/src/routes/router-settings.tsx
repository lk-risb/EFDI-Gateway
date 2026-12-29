import { createFileRoute, redirect } from '@tanstack/react-router'
import { useEffect, useState } from 'react'
import { CheckCircle2, RotateCw, Save } from 'lucide-react'
import { Layout } from '@/components/Layout'
import { PageHeader } from '@/components/PageHeader'
import { CutNow, ExceptionNotes, WhyBlocked, type CutApply } from '@/components/AccessTools'
import { RadarSites } from '@/components/RadarSites'
import { ReleaseRules } from '@/components/ReleaseRules'
import { AccessTab, type Agreement } from '@/components/router-settings/AccessTab'
import { AdvancedTab } from '@/components/router-settings/AdvancedTab'
import { NetworkTab, type EndpointStatus, type FabricPreset } from '@/components/router-settings/NetworkTab'
import { RawConfigCard } from '@/components/router-settings/RawConfig'
import { RouterProcessCard } from '@/components/router-settings/RouterProcess'
import type { SetField } from '@/components/router-settings/shared'
import { Button } from '@/components/ui/button'
import { ConfirmDialog } from '@/components/ui/dialog'
import { LoadView } from '@/components/ui/load-view'
import { Tabs } from '@/components/ui/tabs'
import { useLoad } from '@/hooks/useLoad'
import { apiFetch, apiJson, errorDetail, errorMessage, putLoaded } from '@/lib/api'
import { changedFields, withoutName } from '@/lib/configDiff'
import { notify } from '@/lib/notify'
import type { ConfigFields } from '@/lib/topology'
import { useAuth } from '@/store/auth'

export const Route = createFileRoute('/router-settings')({
  beforeLoad: () => {
    const { token, role } = useAuth.getState()
    if (!token) throw redirect({ to: '/login' })
    if (role !== 'admin' && role !== 'superadmin') throw redirect({ to: '/' })
  },
  component: RouterSettingsPage,
})

// Only for a router that still runs the plaintext bootstrap config: the server says so and has no fields yet.
const EMPTY_FIELDS: ConfigFields = {
  mtls_port: 7447, local_tcp_port: 7448, fabric_endpoint: '', partner_namespace: '', inbound_namespace: '', namespace_prefix: '', publish_prefix: '',
  verify_name_on_connect: false, plugins_loading_enabled: true, fabric_endpoints: [], swarm_endpoints: [], fabric_tls_profile: 'efdi',
  enable_quic: false, quic_port: 7449, mqtt_enabled: false, mqtt_bind: '127.0.0.1:1883', link_lease_ms: 0, link_keep_alive: 0,
  edge_routers: [], trusted_peers: [], partners: [], upstream_limits: [], share_keys: [], gateway_peers: [],
}

interface ConfigAnswer {
  bootstrap?: boolean
  fields: ConfigFields | null
  path: string
  loaded_version: string
  fabric_presets?: FabricPreset[]
  tls_profiles?: Record<string, string>
  plaintext_tls_profiles?: string[]
}

type CheckResult = { upstream_effects?: string[]; warnings?: string[]; changes?: { widening: string[]; narrowing: string[] }; detail?: string }

/** An older admin API answers with fewer fields during a rolling rebuild. */
function normalize(f: ConfigFields): ConfigFields {
  return {
    ...EMPTY_FIELDS, ...f,
    fabric_endpoints: f.fabric_endpoints ?? (f.fabric_endpoint ? [f.fabric_endpoint] : []),
    publish_prefix: f.publish_prefix ?? f.namespace_prefix ?? '',
  }
}

async function send<T>(url: string, method: string, body: unknown): Promise<T> {
  const res = await apiFetch(url, { method, headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body) })
  const answer = await res.json().catch(() => ({ detail: res.statusText }))
  if (!res.ok) throw new Error(errorDetail(answer, res))
  return answer as T
}

function ResultList({ title, items, tone }: { title: string; items?: string[]; tone: string }) {
  if (!items?.length) return null
  return (
    <div className={`rounded-md border border-zinc-200 px-3 py-2 text-xs dark:border-white/10 ${tone}`}>
      <p className="font-medium">{title}</p>
      <ul className="mt-1 list-disc break-words pl-4">{items.map((item) => <li key={item}>{item}</li>)}</ul>
    </div>
  )
}

function CheckSummary({ result, changed }: { result: CheckResult; changed?: string[] }) {
  return (
    <div className="space-y-2">
      <ResultList title="This change widens access" items={result.changes?.widening} tone="text-critical" />
      <ResultList title="This change only takes access away" items={result.changes?.narrowing} tone="text-nominal" />
      <ResultList title="Changed settings" items={changed} tone="" />
      <ResultList title="Warnings" items={result.warnings} tone="text-warning" />
      <ResultList title="Upstream limits, tried against the keys of the last 24 hours" items={result.upstream_effects} tone="text-warning" />
    </div>
  )
}

function RouterSettingsPage() {
  const canWrite = useAuth((s) => s.role) === 'superadmin'
  const { load, reload } = useLoad(() => apiJson<ConfigAnswer>('/api/config'))
  const status = useLoad(() => apiJson<{ fabric_endpoints?: EndpointStatus[] }>('/api/status'), { every: 5000, quiet: true })
  const statuses = Object.fromEntries((status.load.error ? [] : status.load.data?.fabric_endpoints ?? []).map((s) => [s.endpoint, s]))

  // What the server has, and what the form holds. Null until a load succeeds: nothing can be sent before that.
  const [baseline, setBaseline] = useState<ConfigFields | null>(null)
  const [draft, setDraft] = useState<ConfigFields | null>(null)
  // The version of the config the form was filled from. It moves only together with what the form holds.
  const [version, setVersion] = useState('')
  const [agreement, setAgreement] = useState<Agreement | null>(null)
  const [busy, setBusy] = useState<'validate' | 'save' | null>(null)
  const [result, setResult] = useState<CheckResult | null>(null)
  const [pending, setPending] = useState<{ body: ConfigFields; check: CheckResult; changed: string[] } | null>(null)
  const [discard, setDiscard] = useState(false)
  const [due, setDue] = useState(0)
  const [rawDirty, setRawDirty] = useState(false)
  // Counts the writes of the config file that did not come from the raw editor, so that it reads the file again.
  const [revision, setRevision] = useState(0)
  useEffect(() => setRevision((r) => r + 1), [baseline])

  useEffect(() => {
    if (!load.data) return
    const fields = load.data.fields ? normalize(load.data.fields) : EMPTY_FIELDS
    setBaseline(fields)
    setDraft(fields)
    setVersion(load.data.loaded_version)
    setResult(null)
    if (fields.partners.length === 0) { setAgreement(null); return }
    apiJson<Agreement>('/api/config/partners/agreement').then(setAgreement, () => setAgreement(null))
  }, [load.data])

  // What Validate found is about the settings it was given: any change makes it out of date.
  const set: SetField = (key, value) => { setResult(null); setDraft((d) => d && { ...d, [key]: value }) }
  const replace = (patch: Partial<ConfigFields>) => { setResult(null); setDraft((d) => d && { ...d, ...patch }) }
  const dirty = !!draft && JSON.stringify(draft) !== JSON.stringify(baseline)
  const ready = !!draft && !load.error && !busy

  async function check(body: ConfigFields): Promise<CheckResult | null> {
    try {
      const answer = await send<CheckResult>('/api/config/validate', 'POST', body)
      setResult(answer)
      return answer
    } catch (e) { setResult(null); notify.error(errorMessage(e)); return null }
  }
  async function validate() {
    setBusy('validate')
    const answer = await check(draft!)
    if (answer) notify.success(answer.detail ?? 'Zenoh accepted the candidate configuration')
    setBusy(null)
  }
  async function askSave() {
    setBusy('save')
    const body = draft!
    const answer = await check(body)
    if (answer) setPending({ body, check: answer, changed: changedFields(baseline!, body) })
    setBusy(null)
  }
  async function save(body: ConfigFields) {
    const answer = await putLoaded<CheckResult & { restarted?: boolean; status?: string; native_process_restart_required?: boolean; loaded_version: string }>('/api/config', body, version)
    setVersion(answer.loaded_version)
    setBaseline(body)
    setResult(answer)
    const done = answer.restarted ? 'Config validated, applied, and router restarted' : `Config activation status: ${answer.status}`
    notify.success(answer.native_process_restart_required ? `${done}. Native services were restarted for the new namespace.` : done)
  }
  // A form that cannot read the file keeps the same baseline, so the raw text is told to read again here.
  const reread = () => { setRevision((r) => r + 1); return reload() }
  const cut = (kind: string, name: string, apply: CutApply) => {
    // The form may go on only when the cut is the single change since it was filled.
    setVersion((v) => (apply.replaced_version === v ? apply.loaded_version ?? v : v))
    setResult(null)
    setRevision((r) => r + 1)
    setBaseline((f) => f && withoutName(f, kind, name))
    setDraft((f) => f && withoutName(f, kind, name))
  }

  return (
    <Layout>
      <div className="p-4 sm:p-6">
        <PageHeader actions={<CutNow onCut={cut} blocked={rawDirty ? 'Save or discard the raw config text first: a cut writes the same file.' : undefined} />} />

        {load.data?.bootstrap && (
          <p className="mb-4 rounded-md border border-zinc-200 px-3 py-2 text-sm text-warning dark:border-white/10">
            The router is not secured yet: it runs a temporary config without TLS. Upload a CA root, certificate and key on the <a href="/certificates" className="underline">Certificates</a> page, or load a saved config.json5 under Advanced.
          </p>
        )}
        {!canWrite && <p className="mb-4 text-sm text-warning">You can look at these settings. Only a superadmin can change them.</p>}

        <Tabs label="Router settings sections" tabs={[
          { id: 'network', label: 'Network', content: <LoadView load={load} onRetry={() => void reload()}>{(data) => draft && (
            <NetworkTab fields={draft} set={set} replace={replace} canWrite={canWrite && !rawDirty} statuses={statuses}
              presets={data.fabric_presets ?? []} tlsProfiles={data.tls_profiles ?? {}} plaintextProfiles={data.plaintext_tls_profiles ?? []} />
          )}</LoadView> },
          { id: 'access', label: due ? `Access (${due} to fix)` : 'Access', content: (
            <div className="space-y-4">
              <LoadView load={load} onRetry={() => void reload()}>{() => draft && (
                <AccessTab fields={draft} set={set} canWrite={canWrite && !rawDirty} agreement={agreement} />
              )}</LoadView>
              <WhyBlocked />
              <ExceptionNotes onDue={setDue} />
            </div>
          ) },
          { id: 'release', label: 'Release rules', content: <ReleaseRules /> },
          { id: 'radar', label: 'Radar sites', content: <RadarSites /> },
          { id: 'advanced', label: 'Advanced', content: (
            <div className="space-y-4">
              {/* A fieldset, not canWrite: that would remove "Load from file" and move the raw text while it is typed in. */}
              <LoadView load={load} onRetry={() => void reload()}>{(data) => draft && (
                <fieldset disabled={rawDirty} className="contents"><AdvancedTab fields={draft} set={set} canWrite={canWrite} path={data.path} version={version} onLoaded={() => void reread()} /></fieldset>
              )}</LoadView>
              {/* Outside the form's LoadView: the text is needed most when the form cannot read the file. */}
              {canWrite && (
                <>
                  <RawConfigCard localName={baseline?.partner_namespace ?? ''} path={load.data?.path ?? 'config.json5'} formDirty={dirty} revision={revision}
                    onDirty={setRawDirty} onSaved={() => void reread()} />
                  <RouterProcessCard />
                </>
              )}
            </div>
          ) },
        ]} />

        <section aria-label="Save changes" className="sticky bottom-0 z-10 mt-4 flex flex-wrap items-center gap-2 border-t border-zinc-200 bg-zinc-50 py-3 dark:border-white/10 dark:bg-hud-0">
          {result && <div className="max-h-[35vh] w-full overflow-auto" tabIndex={0} role="group" aria-label="Check result"><CheckSummary result={result} /></div>}
          <p className="mr-auto text-xs text-muted" aria-live="polite">
            {!draft ? 'Settings are not loaded.' : rawDirty ? 'The raw config text in Advanced is not saved. Save it there, or reload.' : dirty ? 'You have unsaved changes on Network, Access or Advanced.' : 'No unsaved changes.'}
          </p>
          <Button onClick={() => (dirty || rawDirty ? setDiscard(true) : void reload())}><RotateCw size={14} /> Reload</Button>
          {canWrite && (
            <>
              <Button disabled={!ready} onClick={() => void validate()}><CheckCircle2 size={14} /> {busy === 'validate' ? 'Validating…' : 'Validate'}</Button>
              <Button variant="primary" disabled={!ready || rawDirty} onClick={() => void askSave()}><Save size={14} /> {busy === 'save' ? 'Checking…' : 'Save and restart'}</Button>
            </>
          )}
        </section>

        {pending && (
          <ConfirmDialog title="Save and restart the router?" confirmLabel="Save and restart" onClose={() => setPending(null)} onConfirm={() => save(pending.body)}>
            <p className="mb-2">The router restarts, so every link to it drops for a short time.</p>
            <CheckSummary result={pending.check} changed={pending.changed} />
          </ConfirmDialog>
        )}
        {discard && (
          <ConfirmDialog title="Discard your changes?" confirmLabel="Discard" danger onClose={() => setDiscard(false)} onConfirm={reread}>
            <p>Reload reads the saved settings again. What you changed here is lost.</p>
          </ConfirmDialog>
        )}
      </div>
    </Layout>
  )
}
