import { useEffect, useMemo, useState } from 'react'
import { apiJson, errorMessage } from '@/lib/api'
import { notify } from '@/lib/notify'
import { useAuth } from '@/store/auth'
import { LoadView } from '@/components/ui/load-view'
import { useLoad } from '@/hooks/useLoad'
import { Card, CardHeader } from '@/components/ui/card'
import { Help } from '@/components/ui/field'
import { TakServers } from '@/components/TakServers'
import { EgressRows, useEgressRows } from '@/components/integrations/EgressRows'
import { NvgImportRows, useNvgRows } from '@/components/integrations/NvgImportRows'
import { TakUpload, useTakUpload } from '@/components/integrations/TakUpload'
import { ListEditor } from '@/components/integrations/ListEditor'
import { CONFIG_OWNED_KEYS, FIELD_GROUPS, KNOWN_KEYS, groupConfiguredCount, sectionOf, sortBySection } from '@/components/integrations/fields'
import { ChevronDown, ChevronRight, Download, KeyRound, Save, Settings2, Terminal, Upload, Wrench } from 'lucide-react'

// Service `.env` editor. Lives on the Config tab alongside the router config:
// this edits native-process environment (endpoints, ports, credentials), while
// Router settings edits the router itself. Deliberately fetches on mount and after
// a save only — no polling — so a background refresh never clobbers a field the
// operator is mid-edit.
//
// Groups render as collapsed-by-default accordion cards (one per integration)
// instead of one long always-open form — with 40+ fields across 7 systems,
// showing everything at once made it unclear which field belonged to which
// system. `help` gives per-field guidance for values that aren't obvious from
// the label alone (where to find it, what format is expected).

type ConfigValue = string | { configured: boolean }

type RuntimeConfig = {
  config: Record<string, ConfigValue>
  editable_keys: string[]
}

export function IntegrationSettings() {
  const { role } = useAuth()
  const canWrite = role === 'superadmin'
  const [values, setValues] = useState<Record<string, string>>({})
  const tailscale = (values.EFDI_OVERLAY || 'netbird').trim().toLowerCase() === 'tailscale'
  const [secrets, setSecrets] = useState<Record<string, boolean>>({})
  const [editableKeys, setEditableKeys] = useState<string[]>([])
  const [saving, setSaving] = useState(false)
  const [advancedKey, setAdvancedKey] = useState('')
  const [advancedValue, setAdvancedValue] = useState('')
  const [openGroups, setOpenGroups] = useState<Set<string>>(new Set())
  function toggleGroup(title: string) {
    setOpenGroups(current => {
      const next = new Set(current)
      if (next.has(title)) next.delete(title); else next.add(title)
      return next
    })
  }

  // No polling: a background refresh must never clobber a field the operator is editing.
  const settings = useLoad(() => apiJson<RuntimeConfig>('/api/runtime'))
  const egress = useEgressRows(canWrite)
  const nvg = useNvgRows(canWrite)
  const loaded = settings.load.updatedAt !== null      // never save over settings that were not read
  const load = settings.reload
  const takUpload = useTakUpload(load)

  useEffect(() => {
    const data = settings.load.data
    if (!data) return
    setEditableKeys(data.editable_keys ?? [])
    const nextValues: Record<string, string> = {}
    const nextSecrets: Record<string, boolean> = {}
    for (const [key, value] of Object.entries(data.config)) {
      if (typeof value === 'string') nextValues[key] = value
      else nextSecrets[key] = value.configured
    }
    setValues(nextValues)
    setSecrets(nextSecrets)
  }, [settings.load.data])
  function setValue(key: string, value: string) { setValues(current => ({ ...current, [key]: value })) }

  async function saveConfig() {
    if (!canWrite) return
    setSaving(true)
    try {
      // Only what was changed here, so an old page does not write its old values over someone else's. A configured secret left blank is kept.
      const read = settings.load.data?.config ?? {}
      const payload = Object.fromEntries(Object.entries(values).filter(([key, value]) =>
        value !== read[key] && !CONFIG_OWNED_KEYS.has(key) && !(secrets[key] && !value)))
      await apiJson('/api/runtime/config', { method: 'PUT', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ values: payload }) })
      notify.success('Runtime settings saved. Restart affected services to apply them.')
      await load()
    } catch (e) { notify.error(errorMessage(e)) } finally { setSaving(false) }
  }

  function exportProfile() {
    const configuredSecrets = Object.keys(secrets).filter(key => secrets[key])
    const profile = {
      exported_at: new Date().toISOString(),
      values,
      // Secret values are write-only and never leave the server, so a
      // reimport of this file still needs these re-entered by hand.
      secrets_not_included: configuredSecrets,
    }
    const blob = new Blob([JSON.stringify(profile, null, 2)], { type: 'application/json' })
    const url = URL.createObjectURL(blob)
    const a = document.createElement('a')
    a.href = url
    a.download = 'efdi-integration-settings.json'
    a.click()
    URL.revokeObjectURL(url)
  }

  async function importProfile(file: File) {
    if (!canWrite) return
    try {
      const text = await file.text()
      const parsed = JSON.parse(text)
      const incoming: Record<string, unknown> = (parsed && typeof parsed === 'object' && parsed.values && typeof parsed.values === 'object')
        ? parsed.values
        : parsed
      const allowedKeys = new Set([...KNOWN_KEYS, ...editableKeys])
      let applied = 0
      let skipped = 0
      setValues(current => {
        const next = { ...current }
        for (const [key, value] of Object.entries(incoming ?? {})) {
          if (typeof value !== 'string' || !allowedKeys.has(key)) { skipped += 1; continue }
          next[key] = value
          applied += 1
        }
        return next
      })
      if (applied === 0) throw new Error('No recognized settings found in that file')
      notify.success(`Loaded ${applied} setting${applied === 1 ? '' : 's'} from file${skipped ? ` (${skipped} skipped)` : ''}. Review secrets, then Save settings.`)
    } catch (e) {
      notify.error(errorMessage(e))
    }
  }

  function addAdvanced() {
    const key = advancedKey.trim().toUpperCase()
    if (!/^[A-Z][A-Z0-9_]{0,63}$/.test(key) || (!key.startsWith('CAT') && !key.startsWith('NFFI_') && !KNOWN_KEYS.has(key) && !editableKeys.includes(key))) {
      notify.error('Use an allowed protocol setting such as CAT48_TCP or NFFI_INPUT_TOPIC')
      return
    }
    setValue(key, advancedValue); setAdvancedKey(''); setAdvancedValue('')
  }

  const configuredKeys = useMemo(() => {
    return Array.from(new Set([...Object.keys(values), ...Object.keys(secrets)]))
      .filter(key => !KNOWN_KEYS.has(key) && !CONFIG_OWNED_KEYS.has(key))
      .sort()
  }, [values, secrets])

  function renderSetting(key: string) {
    const secret = secrets[key] !== undefined
    return <label key={key} className="space-y-1">
      <span className="flex items-center gap-1 text-xs text-muted">
        <span className="font-mono">{key}</span>
        {secret && <KeyRound size={11} className="text-warning" />}
        {secret && secrets[key] && <span className="ml-auto text-[10px] text-nominal">configured</span>}
      </span>
      <input
        type={secret ? 'password' : 'text'}
        name={key}
        autoComplete={secret ? 'new-password' : 'off'}
        disabled={!canWrite}
        value={values[key] ?? ''}
        onChange={e => setValue(key, e.target.value)}
        placeholder={secret && secrets[key] ? 'Leave blank to keep current value' : ''}
        className="w-full rounded-md border border-zinc-300 bg-zinc-100 px-2.5 py-2 font-mono text-xs text-zinc-900 focus:outline-none focus:ring-2 focus:ring-accent-ring disabled:opacity-50 dark:border-white/10 dark:bg-hud-2 dark:text-white"
      />
    </label>
  }

  const allOpen = openGroups.size === FIELD_GROUPS.length

  return (
    <Card className="p-5">
      <CardHeader
        title={<><Settings2 size={16} className="text-link" /> Integration settings</>}
        action={
          <div className="flex flex-wrap items-center gap-2">
            <button onClick={exportProfile} title="Download the current non-secret settings as a JSON file" className="flex items-center gap-2 rounded-md border border-zinc-300 px-3 py-2 text-xs text-zinc-600 dark:border-white/10 dark:text-zinc-300"><Download size={13} /> Export</button>
            <label title="Load settings from a previously exported JSON file" className={`flex items-center gap-2 rounded-md border border-zinc-300 px-3 py-2 text-xs text-zinc-600 dark:border-white/10 dark:text-zinc-300 ${canWrite ? 'cursor-pointer' : 'cursor-not-allowed opacity-50'} focus-within:ring-2 focus-within:ring-accent-ring`}>
              <Upload size={13} /> Import
              <input type="file" accept=".json" disabled={!canWrite} className="sr-only"
                onChange={e => { const f = e.target.files?.[0]; if (f) void importProfile(f); e.target.value = '' }} />
            </label>
            <button disabled={!canWrite || !loaded || saving} onClick={saveConfig} className="flex items-center gap-2 rounded-md bg-accent-fill px-3 py-2 text-xs text-accent-text disabled:opacity-50"><Save size={13} /> {saving ? 'Saving…' : 'Save settings'}</button>
          </div>
        }
      >
        <Help text="Open only the integration that you set up." more="Addresses, ports, topics and credentials are saved for this gateway. Export a profile to reuse a good setup on another gateway." />
        <button
          onClick={() => setOpenGroups(allOpen ? new Set() : new Set(FIELD_GROUPS.map(g => g.title)))}
          className="mt-2 min-h-6 self-start text-[11px] text-link underline-offset-2 hover:underline"
        >
          {allOpen ? 'Collapse all' : 'Expand all'}
        </button>
      </CardHeader>

      <div className="mb-3 empty:hidden"><LoadView load={settings.load} onRetry={settings.reload}>{() => null}</LoadView></div>
      <div className="space-y-3">
        {FIELD_GROUPS.map(fullGroup => {
          const groupDef = { ...fullGroup, fields: fullGroup.fields.filter(f => !(f.key === 'TAK_HOST_TAILSCALE' && !tailscale)) }
          const Icon = groupDef.icon
          const isOpen = openGroups.has(groupDef.title)
          const configuredCount = groupConfiguredCount(groupDef, values, secrets)
          return (
            <div key={groupDef.title} className="rounded-md border border-zinc-200 dark:border-white/10">
              <button
                onClick={() => toggleGroup(groupDef.title)}
                className="flex w-full items-center gap-3 px-3 py-2.5 text-left"
                aria-expanded={isOpen}
              >
                {isOpen ? <ChevronDown size={15} className="shrink-0 text-zinc-400" /> : <ChevronRight size={15} className="shrink-0 text-zinc-400" />}
                <Icon size={15} className="shrink-0 text-link" />
                <div className="min-w-0 flex-1">
                  <div className="flex items-center gap-2">
                    <span className="hud-label text-[11px] font-semibold text-zinc-700 dark:text-zinc-200">{groupDef.title}</span>
                    {configuredCount > 0 && (
                      <span className="rounded-full bg-emerald-500/15 px-1.5 py-0.5 text-[10px] font-medium text-nominal">
                        {configuredCount} set
                      </span>
                    )}
                  </div>
                  {!isOpen && <p className="mt-0.5 truncate text-[11px] text-muted">{groupDef.description}</p>}
                </div>
              </button>
              {isOpen && (
                <div className="border-t border-zinc-200 px-3 pb-3 pt-3 dark:border-white/10">
                  <p className="mb-3 text-[11px] text-muted">{groupDef.description}</p>
                  <div className="grid gap-3 sm:grid-cols-2">
                    {sortBySection(groupDef).flatMap((field, i, all) => {
                      const secret = field.secret || secrets[field.key] !== undefined
                      const section = sectionOf(groupDef.title, field.key)
                      const heading = section && section !== (i > 0 ? sectionOf(groupDef.title, all[i - 1].key) : undefined)
                        ? <h4 key={`h-${section}`} className="hud-label mt-1 border-b border-zinc-200 pb-1 text-[10.5px] font-semibold text-muted sm:col-span-2 dark:border-white/10">{section}</h4>
                        : null
                      return [heading, (
                        <label key={field.key} className="space-y-1">
                          <span className="flex items-center gap-1 text-xs text-muted">
                            {field.label}
                            {secret && <KeyRound size={11} className="text-warning" />}
                            {secret && secrets[field.key] && <span className="ml-auto text-[10px] text-nominal">configured</span>}
                          </span>
                          {field.list ? <ListEditor value={values[field.key] ?? ''} onChange={v => setValue(field.key, v)} kind={field.list}
                                                    placeholder={field.listPlaceholder} disabled={!canWrite} /> : <input
                            type={secret ? 'password' : 'text'}
                            name={field.key}
                            autoComplete={secret ? 'new-password' : 'off'}
                            disabled={!canWrite}
                            value={values[field.key] ?? ''}
                            onChange={e => setValue(field.key, e.target.value)}
                            placeholder={secret && secrets[field.key] ? 'Leave blank to keep current value' : field.placeholder}
                            className="w-full rounded-md border border-zinc-300 bg-zinc-100 px-2.5 py-2 font-mono text-xs text-zinc-900 focus:outline-none focus:ring-2 focus:ring-accent-ring disabled:opacity-50 dark:border-white/10 dark:bg-hud-2 dark:text-white"
                          />}
                          {field.help && <span className="block text-[10.5px] leading-snug text-muted">{field.help}</span>}
                        </label>
                      )]
                    })}
                  </div>
                  {groupDef.title === 'TAK and CoT' && <TakUpload canWrite={canWrite} state={takUpload} />}
                  {groupDef.title === 'SitaWare HQ' && (
                    <div className="mt-3 space-y-4">
                      <EgressRows canWrite={canWrite} state={egress} />
                      <NvgImportRows canWrite={canWrite} state={nvg} />
                    </div>
                  )}
                </div>
              )}
            </div>
          )
        })}
      </div>

      <TakServers canWrite={canWrite} values={values} />
      <div className="mt-5 border-t border-zinc-200 pt-4 dark:border-white/10"><h3 className="hud-label flex items-center gap-2 text-[11px] font-semibold text-zinc-600 dark:text-zinc-300"><Wrench size={13} /> Advanced protocol setting</h3><p className="mb-2 mt-1 text-[11px] text-muted">Use this for CATxx_TCP, raw ports, input topics, and other documented `.env` fields.</p><div className="flex gap-2"><input value={advancedKey} onChange={e => setAdvancedKey(e.target.value)} aria-label="Setting name" placeholder="CAT48_TCP" className="w-32 rounded-md border border-zinc-300 bg-zinc-100 px-2.5 py-2 font-mono text-xs dark:border-white/10 dark:bg-hud-2" /><input value={advancedValue} onChange={e => setAdvancedValue(e.target.value)} aria-label="Setting value" placeholder="value" className="min-w-0 flex-1 rounded-md border border-zinc-300 bg-zinc-100 px-2.5 py-2 font-mono text-xs dark:border-white/10 dark:bg-hud-2" /><button disabled={!canWrite} onClick={addAdvanced} className="rounded-md border border-accent-ring/50 px-3 text-xs text-link disabled:opacity-40">Add</button></div></div>
      {configuredKeys.length > 0 && <div className="mt-5 border-t border-zinc-200 pt-4 dark:border-white/10"><h3 className="hud-label text-[11px] font-semibold text-zinc-600 dark:text-zinc-300">Additional deployment settings</h3><p className="mb-3 mt-1 text-[11px] text-muted">These fields are present in the deployment environment but are not tied to a fixed partner form.</p><div className="grid gap-3 sm:grid-cols-2">{configuredKeys.map(renderSetting)}</div></div>}
      <div className="mt-5 rounded-md border border-amber-500/20 bg-amber-500/10 p-3 text-[11px] text-warning"><Terminal size={13} className="mb-1" />Saving changes updates the deployment environment. Restart only the affected service after checking its log; secrets are write-only and never displayed.</div>
    </Card>
  )
}
