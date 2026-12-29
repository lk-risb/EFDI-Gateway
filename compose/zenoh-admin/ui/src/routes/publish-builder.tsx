import { Button } from '@/components/ui/button'
import { Card } from '@/components/ui/card'
import { inputClass } from '@/components/ui/field'
import { LoadView } from '@/components/ui/load-view'
import { useLoad } from '@/hooks/useLoad'
import { createFileRoute, Link, redirect } from '@tanstack/react-router'
import { useEffect, useState } from 'react'
import { Layout } from '@/components/Layout'
import { PageHeader } from '@/components/PageHeader'
import { apiFetch, apiJson, errorDetail, errorMessage } from '@/lib/api'
import { notify } from '@/lib/notify'
import { useAuth } from '@/store/auth'
import { Download, FileCode2, Plus, ShieldCheck, X } from 'lucide-react'

export const Route = createFileRoute('/publish-builder')({
  beforeLoad: () => {
    const { token, role } = useAuth.getState()
    if (!token) throw redirect({ to: '/login' })
    if (role !== 'superadmin') throw redirect({ to: '/' })
  },
  component: PublishBuilderPage,
})

interface Row {
  topic: string
  message: string
  count: number
  interval_s: number
}

interface PublishProfile {
  id: string
  label: string
  cert_subdir: string
  root_ca_filename: string
  client_cert_filename: string
  client_key_filename: string
  router_connect_certificate: string
  router_connect_private_key: string
  router_root_ca: string
  requires_client_cn: boolean
}

interface PublishDefaults {
  current_endpoint: string
  endpoints: string[]
  publish_root: string
  tls_profile: string
  verify_name_on_connect: boolean
  client_cn: string
  cert_dir: string
  profile: PublishProfile
  profiles: PublishProfile[]
  config_path: string
}

function emptyRow(): Row {
  return { topic: '', message: '', count: 1, interval_s: 1.0 }
}

const textareaClass = `${inputClass} min-h-24 font-mono`

function PublishBuilderPage() {
  const [routerEndpoint, setRouterEndpoint] = useState('')
  const [clientCn, setClientCn] = useState('')
  const [certDir, setCertDir] = useState('')
  const [tlsProfile, setTlsProfile] = useState('efdi')
  const [verifyNameOnConnect, setVerifyNameOnConnect] = useState(false)
  const [rows, setRows] = useState<Row[]>([emptyRow()])
  const [generating, setGenerating] = useState(false)
  const [error, setError] = useState('')

  const defaultsLoad = useLoad(() => apiJson<PublishDefaults>('/api/publish-script/defaults'))
  const defaults = defaultsLoad.load.data
  const selectedProfile = defaults?.profiles.find(profile => profile.id === tlsProfile) ?? defaults?.profile
  const loadingDefaults = !defaultsLoad.load.updatedAt

  useEffect(() => {
    const data = defaultsLoad.load.data
    if (!data) return
    setRouterEndpoint(data.current_endpoint)
    setClientCn(data.client_cn)
    setCertDir(data.cert_dir)
    setTlsProfile(data.tls_profile)
    setVerifyNameOnConnect(data.verify_name_on_connect)
    setRows(current => {
      if (current.length !== 1 || current[0].topic.trim()) return current
      const topic = data.publish_root
        ? `${data.publish_root}/health/publish-test/v1`
        : 'health/publish-test/v1'
      return [{...current[0], topic}]
    })
  }, [defaultsLoad.load.data])

  function updateRow(index: number, patch: Partial<Row>) {
    setRows(current => current.map((row, i) => (i === index ? { ...row, ...patch } : row)))
  }

  function addRow() {
    setRows(current => [...current, emptyRow()])
  }

  function removeRow(index: number) {
    setRows(current => current.filter((_, i) => i !== index))
  }

  function validateRows(): string | null {
    if (!routerEndpoint.trim()) return 'Router endpoint is required'
    if (selectedProfile?.requires_client_cn && !clientCn.trim()) {
      return 'Client name (cert CN) is required by the selected TLS profile'
    }
    if (!certDir.trim()) return 'Cert directory is required'
    if (rows.length === 0) return 'At least one row is required'
    for (const row of rows) {
      if (!row.topic.trim()) return 'Every row needs a topic'
      if (row.topic.includes('*')) return 'Publish topics must be concrete and cannot contain wildcards'
      if (row.count < 1) return 'Count must be at least 1'
      if (row.interval_s < 0) return 'Interval must be 0 or more'
    }
    return null
  }

  async function handleGenerate() {
    const validationError = validateRows()
    if (validationError) {
      setError(validationError)
      return
    }
    setError('')
    setGenerating(true)
    try {
      const res = await apiFetch('/api/publish-script', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({
          router_endpoint: routerEndpoint,
          client_cn: clientCn,
          cert_dir: certDir,
          tls_profile: tlsProfile,
          verify_name_on_connect: verifyNameOnConnect,
          rows,
        }),
      })
      if (!res.ok) {
        const err = await res.json().catch(() => ({ detail: res.statusText }))
        throw new Error(errorDetail(err, res))
      }
      const blob = await res.blob()
      const url = URL.createObjectURL(blob)
      const a = document.createElement('a')
      a.href = url
      a.download = 'efdi_publish_script.py'
      document.body.appendChild(a)
      a.click()
      a.remove()
      URL.revokeObjectURL(url)
      notify.success('Script generated')
    } catch (e) {
      notify.error(errorMessage(e))
    } finally {
      setGenerating(false)
    }
  }

  return (
    <Layout>
      <div className="max-w-5xl p-4 sm:p-6">
        <PageHeader />
        <p className="mb-4 text-sm text-muted">
          Add rows, then download a ready-to-run publish script. Nothing is sent from here.
          The router config text and the router process are in <Link to="/router-settings" className="text-link underline">Router settings</Link>, tab Advanced.
        </p>

        <div className="mb-4 empty:hidden"><LoadView load={defaultsLoad.load} onRetry={() => void defaultsLoad.reload()}>{() => null}</LoadView></div>

        <div className="space-y-4">
          <Card title="Connection" description="Where the script connects and which certificate it shows.">
            <div className="grid gap-4 sm:grid-cols-2">
              <label className="space-y-1">
                <span className="text-sm text-zinc-700 dark:text-zinc-300">Router endpoint</span>
                <input
                  className={`${inputClass} font-mono`}
                  value={routerEndpoint}
                  onChange={e => setRouterEndpoint(e.target.value)}
                  placeholder="tls/zenohpeer.nb.efdi:7447"
                />
              </label>
              {selectedProfile?.requires_client_cn ? (
                <label className="space-y-1">
                  <span className="text-sm text-zinc-700 dark:text-zinc-300">Client name (cert CN)</span>
                  <input
                    className={`${inputClass} font-mono`}
                    value={clientCn}
                    onChange={e => setClientCn(e.target.value)}
                    placeholder="router-slot"
                  />
                </label>
              ) : (
                <div className="space-y-1">
                  <span className="text-sm text-zinc-700 dark:text-zinc-300">Client certificate</span>
                  <div className={`${inputClass} text-muted`}>
                    {selectedProfile?.client_cert_filename ?? 'Fixed by TLS profile'}
                  </div>
                </div>
              )}
              <label className="space-y-1">
                <span className="text-sm text-zinc-700 dark:text-zinc-300">Certificate directory</span>
                <input
                  className={`${inputClass} font-mono`}
                  value={certDir}
                  onChange={e => setCertDir(e.target.value)}
                  placeholder="/path/to/your/certs"
                />
              </label>
              <label className="space-y-1">
                <span className="text-sm text-zinc-700 dark:text-zinc-300">TLS profile</span>
                <select
                  className={`${inputClass} font-mono`}
                  value={tlsProfile}
                  onChange={e => {
                    setTlsProfile(e.target.value)
                    const profile = defaults?.profiles.find(item => item.id === e.target.value)
                    if (profile?.id === 'efdi' && defaults?.client_cn) setClientCn(defaults.client_cn)
                  }}
                >
                  {(defaults?.profiles ?? []).map(profile => (
                    <option key={profile.id} value={profile.id}>{profile.label}</option>
                  ))}
                  {!defaults && <option value="efdi">EFDI (EFDI CA)</option>}
                </select>
              </label>
              <label className="flex items-start gap-3 rounded-md border border-zinc-200 p-3 text-sm dark:border-white/10 sm:col-span-2">
                <input
                  type="checkbox"
                  checked={verifyNameOnConnect}
                  onChange={e => setVerifyNameOnConnect(e.target.checked)}
                  className="mt-0.5 accent-accent-fill"
                />
                <span>
                  <span className="block text-zinc-700 dark:text-zinc-300">Verify endpoint name on connect</span>
                  <span className="mt-1 block text-xs text-muted">Mirrors the active Zenoh config connection policy.</span>
                </span>
              </label>
            </div>

            {defaults?.profile && selectedProfile && (
              <div className="mt-4 grid gap-3 border-t border-zinc-200 pt-4 text-xs dark:border-white/10 sm:grid-cols-2">
                <div className="flex items-start gap-2">
                  <ShieldCheck size={15} className="mt-0.5 shrink-0 text-link" />
                  <div>
                    <p className="text-zinc-600 dark:text-zinc-300">Current router TLS identity</p>
                    <p className="mt-1 font-mono text-muted">{defaults.profile.router_connect_certificate}</p>
                    <p className="font-mono text-muted">{defaults.profile.router_connect_private_key}</p>
                    <p className="font-mono text-muted">{defaults.profile.router_root_ca}</p>
                  </div>
                </div>
                <div className="flex items-start gap-2">
                  <FileCode2 size={15} className="mt-0.5 shrink-0 text-muted" />
                  <div>
                    <p className="text-zinc-600 dark:text-zinc-300">Generated script certificate files</p>
                    <p className="mt-1 font-mono text-muted">
                      {certDir || 'bundle directory'} / {selectedProfile.cert_subdir} / {selectedProfile.client_cert_filename}
                    </p>
                    <p className="font-mono text-muted">
                      {certDir || 'bundle directory'} / {selectedProfile.cert_subdir} / {selectedProfile.client_key_filename}
                    </p>
                    <p className="font-mono text-muted">
                      {certDir || 'bundle directory'} / {selectedProfile.cert_subdir} / {selectedProfile.root_ca_filename}
                    </p>
                  </div>
                </div>
              </div>
            )}
          </Card>

          <Card title="Messages" description="One row per topic. A message may have many lines (JSON, XML or other text).">
            <div className="space-y-3">
              {rows.map((row, index) => (
                <div key={index} className="relative rounded-md border border-zinc-200 bg-white p-4 dark:border-white/10 dark:bg-hud-1">
                  <div className="grid grid-cols-1 gap-3 md:grid-cols-[1fr_1.6fr_auto_auto_auto]">
                    <label className="space-y-1">
                      <span className="text-xs uppercase tracking-wide text-muted">Topic</span>
                      <input
                        className={`${inputClass} font-mono`}
                        value={row.topic}
                        onChange={e => updateRow(index, { topic: e.target.value })}
                        placeholder={defaults?.publish_root
                          ? `${defaults.publish_root}/health/status/v1`
                          : 'router-slot/health/status/v1'}
                      />
                      <span className="block text-[11px] text-muted">
                        Use a concrete key. `/**` is an ACL/subscription pattern and cannot be published.
                      </span>
                    </label>
                    <label className="space-y-1">
                      <span className="text-xs uppercase tracking-wide text-muted">Message</span>
                      <textarea
                        className={textareaClass}
                        value={row.message}
                        onChange={e => updateRow(index, { message: e.target.value })}
                        placeholder="hello world"
                      />
                    </label>
                    <label className="space-y-1 w-20">
                      <span className="text-xs uppercase tracking-wide text-muted">Count</span>
                      <input
                        type="number"
                        min={1}
                        className={`${inputClass} font-mono`}
                        value={row.count}
                        onChange={e => updateRow(index, { count: Number(e.target.value) })}
                      />
                    </label>
                    <label className="space-y-1 w-24">
                      <span className="text-xs uppercase tracking-wide text-muted">Interval (s)</span>
                      <input
                        type="number"
                        min={0}
                        step={0.1}
                        className={`${inputClass} font-mono`}
                        value={row.interval_s}
                        onChange={e => updateRow(index, { interval_s: Number(e.target.value) })}
                      />
                    </label>
                    <button
                      type="button"
                      onClick={() => removeRow(index)}
                      aria-label={`Remove row ${index + 1}`}
                      disabled={rows.length === 1}
                      className="mt-6 justify-self-end rounded-md p-2 text-muted transition-colors hover:bg-zinc-200/50 hover:text-critical disabled:opacity-30 dark:hover:bg-white/[0.05] dark:hover:text-critical"
                    >
                      <X size={16} />
                    </button>
                  </div>
                </div>
              ))}
            </div>

            {error && <p role="alert" className="mt-3 text-sm text-critical">{error}</p>}

            <div className="mt-4 flex flex-wrap items-center gap-2">
              <Button variant="primary" disabled={generating || loadingDefaults} onClick={() => void handleGenerate()}>
                <Download size={14} /> {generating ? 'Generating…' : 'Generate Script'}
              </Button>
              <Button onClick={addRow}><Plus size={14} /> Add row</Button>
            </div>
          </Card>
        </div>
      </div>
    </Layout>
  )
}
