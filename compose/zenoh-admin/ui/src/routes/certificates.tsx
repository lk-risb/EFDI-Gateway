import {Card} from '@/components/ui/card'
import {Field, Help, inputClass} from '@/components/ui/field'
import {Link} from '@tanstack/react-router'
import {Button} from '@/components/ui/button'
import {LoadView} from '@/components/ui/load-view'
import {useLoad} from '@/hooks/useLoad'
import {createFileRoute, redirect} from '@tanstack/react-router'
import {useEffect, useState} from 'react'
import {CheckCircle2, Copy, KeyRound, Network, Plus, ShieldAlert, ShieldCheck, UploadCloud} from 'lucide-react'
import {Layout} from '@/components/Layout'
import {PageHeader} from '@/components/PageHeader'
import {InstalledMaterial, type Inventory} from '@/components/InstalledMaterial'
import {StatusPill} from '@/components/StatusPill'
import {Tabs} from '@/components/ui/tabs'
import {Skeleton} from '@/components/Skeleton'
import {apiFetch, apiJson, errorDetail, errorMessage} from '@/lib/api'
import {notify} from '@/lib/notify'
import {useAuth} from '@/store/auth'
import {cn} from '@/lib/utils'

export const Route = createFileRoute('/certificates')({
  beforeLoad: () => {
    const { token, role } = useAuth.getState()
    if (!token) throw redirect({ to: '/login' })
    if (role !== 'superadmin') throw redirect({ to: '/' })
  },
  component: CertificatesPage,
})

interface BootstrapStatus { bootstrap: boolean }
interface CertInfo { name: string; expires_at: string; days_remaining: number }
interface PkiStatus {
  configured: boolean
  available: boolean
  issuer: string | null
  expires_at: string | null
  path_length: number | null
  step_ca_available: boolean
  step_ca_remote?: boolean       // a remote step-ca issued the transport certificate (EFDI_STEP_CA_URL is set)
  managed_trust: {
    ready: boolean
    identity?: string
    namespace_scope?: string
    max_delegation_depth?: number
    expires_at?: string
    error?: string
  }
}
interface Invitation {
  id: string
  child_name: string
  namespace: string
  max_delegation_depth: number
  created_at: string
  expires_at: string
  used_at: string | null
  status: string
  issued_serials: string | null
  token?: string
}

function certState(days: number): 'ok' | 'warn' | 'critical' {
  if (days < 7) return 'critical'
  if (days < 30) return 'warn'
  return 'ok'
}


function CertificatesPage() {
  const health = useLoad(() => apiJson<{ system: { certs: CertInfo[] } }>('/api/health'), { every: 30000 })
  const pkiLoad = useLoad(() => apiJson<PkiStatus>('/api/pki/status'), { every: 30000, quiet: true })
  const invites = useLoad(() => apiJson<Invitation[]>('/api/pki/invitations'), { every: 30000, quiet: true })
  const boot = useLoad(() => apiJson<BootstrapStatus>('/api/certs/bootstrap/status'), { every: 30000, quiet: true })
  const config = useLoad(() => apiJson<{ fields: { partner_namespace: string; namespace_prefix: string } | null }>('/api/config'), { every: 30000, quiet: true })
  const installed = useLoad(() => apiJson<Inventory>('/api/certs/current'), { every: 30000, quiet: true })
  const certs = health.load.data?.system.certs
  const pki = pkiLoad.load.data
  const bootstrapStatus = boot.load.data
  const material = installed.load.data
  // The names below must be the gateway's own before anything is applied with them.
  const namesReady = config.load.updatedAt !== null
  const [childName, setChildName] = useState('')
  const [namespace, setNamespace] = useState('')
  const [depth, setDepth] = useState(0)
  const [hours, setHours] = useState(24)
  const [creating, setCreating] = useState(false)
  const [newInvitation, setNewInvitation] = useState<Invitation | null>(null)
  const maximumChildDepth = pki?.path_length == null ? -1 : pki.path_length - 1
  const canDelegate = Boolean(pki?.available && pki.managed_trust.ready && maximumChildDepth >= 0)

  const [caFile, setCaFile] = useState<File | null>(null)
  const [certFile, setCertFile] = useState<File | null>(null)
  const [keyFile, setKeyFile] = useState<File | null>(null)
  const [bootPartnerNamespace, setBootPartnerNamespace] = useState('')
  const [bootNamespacePrefix, setBootNamespacePrefix] = useState('EFDI')
  const [uploading, setUploading] = useState(false)
  // A new number gives empty file fields: the browser keeps their names otherwise.
  const [formKey, setFormKey] = useState(0)
  // Asking the step-ca directly: a one-time token (scripts/pki/new-token.sh) instead of uploading files.
  const [stepCaUrl, setStepCaUrl] = useState('')
  const [stepCaFingerprint, setStepCaFingerprint] = useState('')
  const [stepCaToken, setStepCaToken] = useState('')
  const [stepCaRequesting, setStepCaRequesting] = useState(false)

  function load() {
    for (const one of [health, pkiLoad, invites, boot, config, installed]) void one.reload()
  }

  // Prefill so rotating an already-secured identity doesn't require retyping what
  // the pod already knows. A typed value stays.
  useEffect(() => {
    const fields = config.load.data?.fields
    if (!fields) return
    setBootPartnerNamespace(current => current || fields.partner_namespace)
    setBootNamespacePrefix(current => (current && current !== 'EFDI') ? current : fields.namespace_prefix)
  }, [config.load.data])

  // Best-effort convenience: read the certificate's own CN so the operator
  // doesn't have to run `openssl x509 -noout -subject` and copy it in by
  // hand. Never overwrites a value already typed, and any failure (not a
  // real cert yet, network hiccup, no CN present) is silently ignored — this
  // is a prefill, not a validation step, and /bootstrap's own server-side
  // checks are what actually enforce correctness on submit.
  async function inspectCertFile(file: File) {
    try {
      const form = new FormData()
      form.append('certificate', file)
      const body = await apiJson<{ common_name: string | null }>('/api/certs/inspect', {
        method: 'POST', body: form,
      })
      if (body.common_name) {
        setBootPartnerNamespace(current => current || body.common_name!)
      }
    } catch {
      // best-effort — leave the field for the operator to fill in by hand
    }
  }

  async function requestFromStepCa(event: React.FormEvent) {
    event.preventDefault()
    setStepCaRequesting(true)
    try {
      const form = new FormData()
      form.append('ca_url', stepCaUrl)
      form.append('fingerprint', stepCaFingerprint)
      form.append('token', stepCaToken)
      form.append('partner_namespace', bootPartnerNamespace)
      form.append('namespace_prefix', bootNamespacePrefix)
      const response = await apiFetch('/api/certs/step-ca', { method: 'POST', body: form })
      const body = await response.json().catch(() => ({ detail: response.statusText }))
      if (!response.ok) throw new Error(errorDetail(body, response))
      notify.success('Certificate issued by the CA and applied. It renews itself. This page may blip for a few seconds while the admin service restarts.')
      setStepCaToken('')
    } catch (error) {
      notify.error(errorMessage(error))
    } finally {
      setStepCaRequesting(false)
      setTimeout(load, 6000)
    }
  }

  async function uploadBootstrapIdentity(event: React.FormEvent) {
    event.preventDefault()
    if (!caFile || !certFile || !keyFile) {
      notify.error('CA root, certificate, and private key are all required')
      return
    }
    setUploading(true)
    try {
      const form = new FormData()
      form.append('ca_root', caFile)
      form.append('certificate', certFile)
      form.append('private_key', keyFile)
      form.append('partner_namespace', bootPartnerNamespace)
      form.append('namespace_prefix', bootNamespacePrefix)
      const response = await apiFetch('/api/certs/bootstrap', { method: 'POST', body: form })
      const body = await response.json().catch(() => ({ detail: response.statusText }))
      if (!response.ok) throw new Error(errorDetail(body, response))
      notify.success(bootstrapStatus?.bootstrap === false
        ? 'Certificates rotated and applied. This page may blip for a few seconds while the admin service restarts.'
        : 'Certificates applied — router switched to mTLS. This page may blip for a few seconds while the admin service restarts.')
      setCaFile(null)
      setCertFile(null)
      setKeyFile(null)
      setFormKey(current => current + 1)
    } catch (error) {
      notify.error(errorMessage(error))
    } finally {
      setUploading(false)
      // The admin container recreates itself to pick up the new namespace —
      // this request's own connection may die mid-flight either way, so
      // always re-check state after a delay rather than trusting the outcome
      // of this specific fetch.
      setTimeout(load, 6000)
    }
  }

  useEffect(() => {
    if (maximumChildDepth >= 0 && depth > maximumChildDepth) setDepth(maximumChildDepth)
  }, [depth, maximumChildDepth])

  async function createInvitation(event: React.FormEvent) {
    event.preventDefault()
    setCreating(true)
    try {
      const response = await apiFetch('/api/pki/invitations', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ child_name: childName, namespace, max_delegation_depth: depth, expires_in_hours: hours }),
      })
      const body = await response.json().catch(() => ({ detail: response.statusText }))
      if (!response.ok) throw new Error(errorDetail(body, response))
      setNewInvitation(body)
      setChildName('')
      setNamespace('')
      notify.success('Single-use router enrollment invitation created')
      await invites.reload()
    } catch (error) {
      notify.error(errorMessage(error))
    } finally {
      setCreating(false)
    }
  }

  async function copyToken() {
    if (!newInvitation?.token) return
    await navigator.clipboard.writeText(newInvitation.token)
    notify.success('Enrollment token copied')
  }

  const unsecured = bootstrapStatus?.bootstrap === true
  const status = (
    <div className="space-y-4">
      <div>
        <h2 className="mb-3 text-sm font-semibold text-zinc-900 dark:text-zinc-100">Local trust material</h2>
        <div className="mb-6 grid grid-cols-1 gap-3 sm:grid-cols-2 lg:grid-cols-3">
          <div className="col-span-full empty:hidden"><LoadView load={health.load} onRetry={health.reload} isEmpty={h => h.system.certs.length === 0} empty="No local certificates found."
            skeleton={<div className="hud-card hud-glass border border-zinc-200 dark:border-white/10 p-4"><Skeleton className="mb-3 h-3 w-24" /><Skeleton className="mb-2 h-4 w-32" /><Skeleton className="h-3 w-20" /></div>}>{() => null}</LoadView></div>
          {certs?.map(cert => {
            const state = certState(cert.days_remaining)
            const color = state === 'critical' ? 'text-critical' : state === 'warn' ? 'text-warning' : 'text-nominal'
            return <div key={cert.name} className="hud-card hud-glass border border-zinc-200 dark:border-white/10 p-4"><p className="hud-label text-[10px] text-muted">{cert.name}</p><p className="mt-2 font-mono text-sm">{cert.expires_at}</p><p className={cn('mt-2 text-xs', color)}>{cert.days_remaining} days remaining</p></div>
          })}
        </div>

      </div>
      <div>
        <div className="mb-5 empty:hidden"><LoadView load={pkiLoad.load} onRetry={pkiLoad.reload}>{() => null}</LoadView></div>
        {pki && <>
          <div className="mb-5 flex flex-wrap items-center gap-2 text-xs">
            <span className="flex items-center gap-1">
              {pki?.available ? <CheckCircle2 size={13} /> : <ShieldAlert size={13} />}
              <StatusPill text={pki?.available ? 'router CA available' : 'router CA unavailable'} tone={pki?.available ? 'ok' : 'warn'} />
            </span>
            <span className="flex items-center gap-1">
              {pki?.managed_trust.ready ? <ShieldCheck size={13} /> : <ShieldAlert size={13} />}
              <StatusPill text={pki?.managed_trust.ready ? 'delegation chain verified' : 'managed trust unavailable'} tone={pki?.managed_trust.ready ? 'ok' : 'warn'} />
            </span>
            <span className="flex items-center gap-1">
              {(pki?.step_ca_available || pki?.step_ca_remote) ? <CheckCircle2 size={13} /> : <ShieldAlert size={13} />}
              <StatusPill text={(pki?.step_ca_available || pki?.step_ca_remote) ? (pki?.step_ca_remote && !pki?.step_ca_available ? 'step-ca (remote) issues the transport certificate' : 'step-ca leaf issuer ready') : 'step-ca leaf issuer unavailable'} tone={(pki?.step_ca_available || pki?.step_ca_remote) ? 'ok' : 'warn'} />
            </span>
            <span className="flex items-center gap-1"><ShieldCheck size={13} /> <StatusPill text="router-generated private keys" tone="neutral" /></span>
            <span className="flex items-center gap-1"><Network size={13} /> <StatusPill text="bounded delegation depth" tone="neutral" /></span>
          </div>
          <ul className="mb-5 space-y-1 text-xs text-warning empty:hidden">
            {!pki.available && <li>This gateway has no router CA, so it cannot create invitations. Give a router a one-time token on the <Link to="/gateways" search={{ tab: 'maintenance' }} className="text-link underline">Gateways</Link> page instead.</li>}
            {!pki.managed_trust.ready && <li>Signed policy is off. Make the policy signer on the certificate authority host, install its two files here, then restart the admin service.</li>}
            {!(pki.step_ca_available || pki.step_ca_remote) && <li>The transport certificate does not renew by itself. Use Replace certificates and ask the certificate authority for one.</li>}
          </ul>
        </>}

          <Card>
            <h2 className="mb-3 text-sm font-semibold text-zinc-900 dark:text-zinc-100">Issuer status</h2>
            {!pki && <p className="text-xs text-muted">{pkiLoad.load.error ? 'Not known. See the message above.' : 'Loading…'}</p>}
            {pki && <dl className="hud-kv">
              <dt>Mode</dt><dd>{pki?.configured ? 'managed router CA' : 'not configured'}</dd>
              <dt>CA availability</dt><dd className={pki?.available ? 'text-nominal' : 'text-warning'}>{pki?.available ? 'certificate and key verified' : 'signing disabled'}</dd>
              <dt>Managed trust</dt><dd title={pki?.managed_trust.error}>{pki?.managed_trust.ready ? 'identity and delegation chain verified' : (pki?.managed_trust.error ?? 'unavailable')}</dd>
              <dt>Transport issuer</dt><dd>{(pki?.step_ca_available || pki?.step_ca_remote) ? 'step-ca short-lived leaf issuer' : 'router CA fallback'}</dd>
              <dt>Issuer</dt><dd className="break-all font-mono">{pki?.issuer ?? '—'}</dd>
              <dt>Router identity</dt><dd className="break-all font-mono">{pki?.managed_trust.identity ?? '—'}</dd>
              <dt>Namespace scope</dt><dd className="break-all font-mono">{pki?.managed_trust.namespace_scope ?? '—'}</dd>
              <dt>Expires</dt><dd>{pki?.expires_at ?? '—'}</dd>
              <dt>CA path length</dt><dd>{pki?.path_length ?? 'not delegated'}{maximumChildDepth >= 0 ? ` · enrolled router maximum ${maximumChildDepth}` : ''}</dd>
              <dt>Key boundary</dt><dd>Router CA remains in the host control agent; the policy signer is mounted read-only in the admin API</dd>
            </dl>}
          </Card>

      </div>
    </div>
  )
  const named = namesReady && Boolean(bootPartnerNamespace.trim() && bootNamespacePrefix.trim())
  const replace = (
    <div className="space-y-4">
      {unsecured && <p className="flex items-center gap-2 text-sm text-warning"><ShieldAlert size={16} /> This router is not secured yet: it runs without TLS. Give it certificates in one of the two ways below.</p>}
      <div className="empty:hidden"><LoadView load={config.load} onRetry={config.reload}>{() => null}</LoadView></div>
      <div className="empty:hidden"><LoadView load={installed.load} onRetry={installed.reload}>{() => null}</LoadView></div>
      <InstalledMaterial title="Installed now: router identity" set={material?.router} settings={material?.settings} />

      <Card title="Names on the certificate" description="Both ways below use these two names.">
        <div className="grid gap-3 sm:grid-cols-2">
          <Field label="Name of this gateway" help="The last part of its data root." more="PARTNER_NAMESPACE. A new certificate for another name moves the gateway to that name.">
            <input className={`${inputClass} font-mono`} value={bootPartnerNamespace} onChange={event => setBootPartnerNamespace(event.target.value)} placeholder="gateway1" />
          </Field>
          <Field label="Organisation path" help="The path in front of the name." more="NAMESPACE_PREFIX, for example XX/CMD.">
            <input className={`${inputClass} font-mono`} value={bootNamespacePrefix} onChange={event => setBootNamespacePrefix(event.target.value)} />
          </Field>
        </div>
      </Card>

      <Card title="Upload certificate files" description="The router and the console restart for a short time.">
        <Help more="Use the CA root, certificate and private key from scripts/gen-certs.sh, or from the issuer of your organisation." />
        <form key={formKey} onSubmit={uploadBootstrapIdentity} className="grid gap-3 sm:grid-cols-2">
              <label className="text-xs text-muted">
                CA root (.crt or .pem)
                <input type="file" required accept=".pem,.crt,.cer"
                  onChange={event => setCaFile(event.target.files?.[0] ?? null)}
                  className="mt-1 block w-full text-xs text-muted file:mr-3 file:rounded-md file:border-0 file:bg-zinc-200 file:px-3 file:py-1.5 file:text-xs file:text-zinc-900 dark:file:bg-white/10 dark:file:text-white" />
              </label>
              <label className="text-xs text-muted">
                Certificate (.crt or .pem)
                <input type="file" required accept=".pem,.crt,.cer"
                  onChange={event => {
                    const file = event.target.files?.[0] ?? null
                    setCertFile(file)
                    if (file) void inspectCertFile(file)
                  }}
                  className="mt-1 block w-full text-xs text-muted file:mr-3 file:rounded-md file:border-0 file:bg-zinc-200 file:px-3 file:py-1.5 file:text-xs file:text-zinc-900 dark:file:bg-white/10 dark:file:text-white" />
              </label>
              <label className="text-xs text-muted">
                Private key (.key or .pem)
                <input type="file" required accept=".pem,.key"
                  onChange={event => setKeyFile(event.target.files?.[0] ?? null)}
                  className="mt-1 block w-full text-xs text-muted file:mr-3 file:rounded-md file:border-0 file:bg-zinc-200 file:px-3 file:py-1.5 file:text-xs file:text-zinc-900 dark:file:bg-white/10 dark:file:text-white" />
              </label>
              <Button type="submit" variant="primary" disabled={uploading || !named} className="sm:col-span-2">
                <UploadCloud size={14} /> {uploading ? 'Applying…' : bootstrapStatus?.bootstrap === true ? 'Upload and switch to mTLS' : 'Upload and rotate identity'}
              </Button>
        </form>
      </Card>

      <Card title="Ask the certificate authority" description="No files to move. The gateway makes its own key and renews the certificate later.">
        <Help text="You need a one-time token for this gateway name." more="The holder of the provisioner password runs scripts/pki/new-token.sh for this name and gives you the token. It is valid for a few minutes and works once." />
        <form onSubmit={requestFromStepCa} className="grid gap-3 sm:grid-cols-2">
              <label className="text-xs text-muted">
                CA URL
                <input className={`${inputClass} mt-1 font-mono`} value={stepCaUrl}
                  onChange={event => setStepCaUrl(event.target.value)}
                  placeholder="https://ca1.example.org:9000" required />
              </label>
              <label className="text-xs text-muted">
                CA root fingerprint (sha256)
                <input className={`${inputClass} mt-1 font-mono`} value={stepCaFingerprint}
                  onChange={event => setStepCaFingerprint(event.target.value)}
                  placeholder="64 hex digits" required />
              </label>
              <label className="text-xs text-muted sm:col-span-2">
                One-time token
                <input type="password" autoComplete="off" className={`${inputClass} mt-1 font-mono`} value={stepCaToken}
                  onChange={event => setStepCaToken(event.target.value)} required />
              </label>
              <Button type="submit" disabled={stepCaRequesting || !named} className="sm:col-span-2">
                <ShieldAlert size={14} /> {stepCaRequesting ? 'Asking the CA…' : 'Request certificate from the CA and apply'}
              </Button>
            </form>
      </Card>
    </div>
  )
  const enrollment = (
    <div>
      <div className="mb-6">
          <Card>
            <h2 className="mb-3 text-sm font-semibold text-zinc-900 dark:text-zinc-100">Create router enrollment</h2>
            <form onSubmit={createInvitation} className="grid gap-3 sm:grid-cols-2">
              <label className="text-xs text-muted">Router name<input className={`${inputClass} mt-1`} value={childName} onChange={event => setChildName(event.target.value)} placeholder="Branch router" required /></label>
              <label className="text-xs text-muted">Namespace<input className={`${inputClass} mt-1 font-mono`} value={namespace} onChange={event => setNamespace(event.target.value)} placeholder="region/branch-1" required /></label>
              <label className="text-xs text-muted">Delegation depth<input type="number" min={0} max={Math.max(0, maximumChildDepth)} disabled={!canDelegate} className={`${inputClass} mt-1 disabled:opacity-50`} value={depth} onChange={event => setDepth(Number(event.target.value))} /></label>
              <label className="text-xs text-muted">Invitation lifetime (hours)<input type="number" min={1} max={168} className={`${inputClass} mt-1`} value={hours} onChange={event => setHours(Number(event.target.value))} /></label>
              <Button type="submit" variant="primary" disabled={creating || !canDelegate} className="sm:col-span-2">
                <Plus size={14} /> {creating ? 'Creating…' : 'Create invitation'}
              </Button>
            </form>
          </Card>
      </div>
        {newInvitation?.token && (
          <div className="mb-6 rounded-md border border-amber-500/30 bg-amber-500/10 p-4">
            <p className="hud-label text-xs text-warning">Shown once · enrollment token</p>
            <div className="mt-2 flex gap-2"><code className="min-w-0 flex-1 break-all rounded-md bg-black/5 p-2 text-xs dark:bg-black/30">{newInvitation.token}</code><button onClick={copyToken} className="rounded-md border border-amber-500/30 px-3 text-warning" aria-label="Copy token"><Copy size={15} /></button></div>
            <p className="mt-2 text-xs text-muted">The router generates all three private keys locally and submits only its router-CA, transport, and policy-signer CSRs with this token.</p>
          </div>
        )}

        <h2 className="mb-3 text-sm font-semibold text-zinc-900 dark:text-zinc-100">Enrollment activity</h2>
        <div className="relative overflow-hidden rounded-md border border-zinc-200 hud-glass dark:border-white/10">
          <LoadView load={invites.load} onRetry={invites.reload} isEmpty={r => r.length === 0} empty="No router invitations created.">{invitations => <>{invitations.map(invitation => (
            <div key={invitation.id} className="grid gap-3 border-b border-zinc-100 p-4 last:border-0 sm:grid-cols-[minmax(10rem,1fr)_8rem_8rem_9rem] dark:border-white/5">
              <div><p className="text-sm font-medium">{invitation.child_name}</p><p className="font-mono text-xs text-muted">{invitation.namespace}</p></div>
              <span className="flex items-center gap-1"><KeyRound size={12} /><StatusPill text={invitation.status} tone={invitation.status === 'used' ? 'ok' : 'warn'} /></span>
              <span className="text-xs text-muted">depth {invitation.max_delegation_depth}</span>
              <span className="text-xs text-muted">expires {new Date(invitation.expires_at).toLocaleString()}</span>
            </div>
          ))}</>}</LoadView>
        </div>
    </div>
  )
  const tabs = [
    { id: 'status', label: 'Status', content: status },
    { id: 'replace', label: 'Replace certificates', content: replace },
    { id: 'enrollment', label: 'Enrollment', content: enrollment },
  ]

  return (
    <Layout>
      <div className="p-4 sm:p-6">
        <PageHeader count={certs?.length} countLabel="local identities"
          actions={bootstrapStatus?.bootstrap === false && <StatusPill text="router secured (mTLS)" tone="ok" />} />
        <div className="mb-5 empty:hidden"><LoadView load={boot.load} onRetry={boot.reload}>{() => null}</LoadView></div>
        {/* A router that is not secured has one job: give it certificates. */}
        <Tabs key={String(unsecured)} label="Certificate sections" initial={unsecured ? 'replace' : 'status'} tabs={tabs} />
      </div>
    </Layout>
  )
}
