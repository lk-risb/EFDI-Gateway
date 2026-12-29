import { useEffect, useState } from 'react'
import { ArrowDown, ArrowUp, GripVertical, Plus, Trash2 } from 'lucide-react'
import { Card } from '@/components/ui/card'
import { Field, FieldGroup } from '@/components/ui/field'
import { Toggle } from '@/components/ui/toggle'
import { Button } from '@/components/ui/button'
import { help } from './help'
import { LineList, mono, type TabProps } from './shared'

export interface FabricPreset { label: string; endpoints: string[]; profile: string }
export interface EndpointStatus { endpoint: string; state: 'connected' | 'degraded' | 'disconnected'; detail: string }

const STATE = {
  connected: ['bg-emerald-500', 'border-emerald-500/60'],
  degraded: ['bg-amber-500', 'border-amber-500/60'],
  disconnected: ['bg-red-500', 'border-red-500/60'],
} as const

const icon = 'flex size-6 items-center justify-center rounded text-muted hover:bg-zinc-200 disabled:opacity-30 dark:hover:bg-white/10'

function parseFabricEndpoint(v: string): { host: string; port: number } {
  const m = v.match(/^(?:tls|tcp)\/(.+):(\d+)$/)
  return m ? { host: m[1], port: Number(m[2]) } : { host: v, port: 7447 }
}

interface Props extends TabProps {
  replace: (patch: Partial<TabProps['fields']>) => void
  presets: FabricPreset[]
  tlsProfiles: Record<string, string>
  plaintextProfiles: string[]
  statuses: Record<string, EndpointStatus>
}

export function NetworkTab({ fields, set, canWrite, replace, presets, tlsProfiles, plaintextProfiles, statuses }: Props) {
  // Each TLS profile keeps its own endpoint list, so switching to a preset and back restores what was there.
  const [memory, setMemory] = useState<Record<string, string[]>>({})
  useEffect(() => {
    setMemory((mem) => ({ ...mem, [fields.fabric_tls_profile]: fields.fabric_endpoints }))
  }, [fields.fabric_endpoints, fields.fabric_tls_profile])

  const rows = fields.fabric_endpoints.length > 0 ? fields.fabric_endpoints : fields.fabric_endpoint ? [fields.fabric_endpoint] : ['']
  const stored = () => (fields.fabric_endpoints.length > 0 ? [...fields.fabric_endpoints] : fields.fabric_endpoint ? [fields.fabric_endpoint] : [])
  const commit = (endpoints: string[]) => replace({ fabric_endpoint: endpoints[0] ?? '', fabric_endpoints: endpoints })
  function setEndpoint(index: number, value: string) {
    const endpoints = stored()
    while (endpoints.length <= index) endpoints.push('')
    endpoints[index] = value
    commit(endpoints)
  }
  // The order is the dial order: the first is the primary uplink.
  const [drag, setDrag] = useState<number | null>(null)
  function move(from: number, to: number) {
    const endpoints = stored()
    if (from === to || to < 0 || from >= endpoints.length || to >= endpoints.length) return
    const [moved] = endpoints.splice(from, 1)
    endpoints.splice(to, 0, moved)
    commit(endpoints)
  }

  const isRoot = fields.fabric_endpoints.length === 0 && !fields.fabric_endpoint
  const pill = (active: boolean) => `rounded-full border px-2.5 py-1 text-xs disabled:opacity-50 ${
    active ? 'border-accent-ring bg-accent-ring/10 font-medium text-link' : 'border-zinc-300 text-muted dark:border-zinc-700'}`
  const number = (key: 'mtls_port' | 'local_tcp_port' | 'quic_port' | 'link_lease_ms' | 'link_keep_alive', min: number, max: number, step?: number) => (
    <input type="number" min={min} max={max} step={step} disabled={!canWrite} className={mono}
      value={fields[key]} onChange={(e) => set(key, Number(e.target.value))} />
  )
  const scheme = plaintextProfiles.includes(fields.fabric_tls_profile) ? 'tcp' : 'tls'

  return (
    <div className="grid items-start gap-4 lg:grid-cols-2">
      <Card title="Uplinks" className="lg:col-span-2">
        <div className="space-y-4">
          <FieldGroup legend="Fabric endpoints" help="The routers this gateway dials over mTLS. Use two or more for spare uplinks.">
            <div className="mb-2 flex flex-wrap items-center gap-2">
              <span className="text-xs text-muted">Switch fabric:</span>
              <button type="button" disabled={!canWrite} aria-pressed={isRoot} className={pill(isRoot)}
                onClick={() => replace({ fabric_endpoint: '', fabric_endpoints: [], fabric_tls_profile: 'efdi' })}>Root / no upstream</button>
              {presets.map((p) => {
                const active = !isRoot && fields.fabric_tls_profile === p.profile
                return (
                  <button key={p.label} type="button" disabled={!canWrite} aria-pressed={active} className={pill(active)}
                    onClick={() => {
                      const endpoints = memory[p.profile]?.length ? memory[p.profile] : p.endpoints
                      replace({ fabric_endpoint: endpoints[0] ?? '', fabric_endpoints: endpoints, fabric_tls_profile: p.profile, verify_name_on_connect: true })
                    }}>{p.label}</button>
                )
              })}
            </div>
            <div className="space-y-2">
              {rows.map((endpoint, index) => {
                const parsed = parseFabricEndpoint(endpoint)
                const status = statuses[endpoint]
                const [dot, border] = status ? STATE[status.state] : ['bg-zinc-500', 'border-zinc-300 dark:border-white/10']
                return (
                  <div key={index} className={`flex flex-wrap items-center gap-2 ${drag === index ? 'opacity-50' : ''}`}
                    onDragOver={(e) => { if (drag !== null) e.preventDefault() }}
                    onDrop={(e) => { e.preventDefault(); if (drag !== null) move(drag, index); setDrag(null) }}>
                    {rows.length > 1 && (
                      <div className="flex items-center gap-0.5">
                        <span draggable={canWrite} onDragStart={(e) => { e.dataTransfer.effectAllowed = 'move'; setDrag(index) }} onDragEnd={() => setDrag(null)}
                          className={`rounded p-1 text-muted ${canWrite ? 'cursor-grab active:cursor-grabbing' : 'opacity-40'}`} title="Drag to change the order" aria-hidden="true">
                          <GripVertical size={15} />
                        </span>
                        <button type="button" className={icon} disabled={!canWrite || index === 0} onClick={() => move(index, index - 1)} aria-label={`Move endpoint ${index + 1} up`}><ArrowUp size={12} /></button>
                        <button type="button" className={icon} disabled={!canWrite || index === rows.length - 1} onClick={() => move(index, index + 1)} aria-label={`Move endpoint ${index + 1} down`}><ArrowDown size={12} /></button>
                      </div>
                    )}
                    <div className={`flex min-w-40 flex-1 items-center gap-2 rounded-md border bg-white px-3 focus-within:ring-2 focus-within:ring-accent-ring dark:bg-hud-2 ${border}`}
                      title={status?.detail ?? 'The state shows after saving'}>
                      <span className={`h-2.5 w-2.5 shrink-0 rounded-full ${dot}`} />
                      <span className="shrink-0 text-sm text-muted">{scheme}://</span>
                      <input type="text" disabled={!canWrite} placeholder="host or NetBird name" aria-label={`Endpoint ${index + 1} host`}
                        className="min-w-0 flex-1 bg-transparent py-2 font-mono text-sm disabled:opacity-50"
                        value={parsed.host} onChange={(e) => setEndpoint(index, e.target.value ? `${scheme}/${e.target.value}:${parsed.port}` : '')} />
                    </div>
                    <span className="sr-only">{status ? status.state : ''}</span>
                    <input type="number" min={1} max={65535} disabled={!canWrite} aria-label={`Endpoint ${index + 1} port`} className={`${mono} !w-24`}
                      value={parsed.port} onChange={(e) => setEndpoint(index, parsed.host ? `${scheme}/${parsed.host}:${e.target.value}` : '')} />
                    {rows.length > 1 && (
                      <button type="button" className={icon} disabled={!canWrite} aria-label={`Remove endpoint ${index + 1}`}
                        onClick={() => { const e = stored(); e.splice(index, 1); commit(e) }}><Trash2 size={15} /></button>
                    )}
                  </div>
                )
              })}
              <Button variant="link" size="sm" disabled={!canWrite}
                onClick={() => replace({ fabric_endpoints: [...(stored().length ? stored() : ['']), ''] })}>
                <Plus size={13} /> Add direct link
              </Button>
            </div>
          </FieldGroup>
          <Field label="Fabric mTLS identity" help="The certificate, key and trust roots used for every TLS link of this router." more="Choose the profile that belongs to the selected federation endpoint.">
            <select disabled={!canWrite} className={mono} value={fields.fabric_tls_profile} onChange={(e) => set('fabric_tls_profile', e.target.value)}>
              {Object.entries(tlsProfiles).map(([name, label]) => <option key={name} value={name}>{label}</option>)}
            </select>
          </Field>
          <Field label="Swarm routers (new EFDI root)" {...help('Swarm routers (new EFDI root)')}>
            <LineList rows={2} disabled={!canWrite} value={fields.swarm_endpoints} onChange={(v) => set('swarm_endpoints', v)} />
          </Field>
          <Toggle label="Verify name on connect" disabled={!canWrite} {...help('Verify name on connect')}
            checked={fields.verify_name_on_connect} onChange={(v) => set('verify_name_on_connect', v)} />
        </div>
      </Card>

      <Card title="Listeners and link">
        <div className="space-y-4">
          <Field label="Local mTLS port" {...help('Local mTLS port')}>{number('mtls_port', 1, 65535)}</Field>
          <Field label="Local TCP port" {...help('Local TCP port')}>{number('local_tcp_port', 1, 65535)}</Field>
          <Toggle label="Enable QUIC listener" disabled={!canWrite} {...help('Enable QUIC listener')}
            checked={fields.enable_quic} onChange={(v) => set('enable_quic', v)} />
          {fields.enable_quic && <Field label="QUIC port" {...help('QUIC port')}>{number('quic_port', 1, 65535)}</Field>}
          <Field label="Link lease (ms)" {...help('Link lease (ms)')}>{number('link_lease_ms', 0, 120000, 500)}</Field>
          <Field label="Keep-alives per lease" {...help('Keep-alives per lease')}>{number('link_keep_alive', 0, 20)}</Field>
        </div>
      </Card>

      <Card title="Namespace">
        <div className="space-y-4">
          <p className="text-xs text-warning">A change here restarts the router and the native services.</p>
          {([['Data publish prefix', 'publish_prefix'], ['Org namespace prefix', 'namespace_prefix'], ['Partner namespace', 'partner_namespace'], ['Inbound namespace', 'inbound_namespace']] as const).map(([label, key]) => (
            <Field key={key} label={label} {...help(label)}>
              <input type="text" disabled={!canWrite} className={mono} value={fields[key]} onChange={(e) => set(key, e.target.value)}
                placeholder={key === 'publish_prefix' ? 'empty = slot root' : undefined} />
            </Field>
          ))}
        </div>
      </Card>
    </div>
  )
}
