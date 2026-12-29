import {CheckCircle2, ShieldAlert} from 'lucide-react'

export interface CertificateInfo {
  subject: string
  issuer: string
  serial: string
  not_before: string
  not_after: string
  days_left: number
  sans: string[]
  is_ca: boolean
  sha256: string
}
export interface PemFile { present: boolean; error?: string; certificates?: CertificateInfo[] }
export interface KeyFile { present: boolean; error?: string; type?: string; matches_certificate?: boolean | null }
export interface MaterialSet { directory: string; ca_root: PemFile; certificate: PemFile; private_key: KeyFile }
export interface Inventory {
  settings: { partner_namespace: string; namespace_prefix: string; step_ca_url: string; issued_by: string }
  router: MaterialSet
  client: MaterialSet
}

const day = (iso: string) => new Date(iso).toLocaleDateString()
const tone = (days: number) => (days < 7 ? 'text-critical' : days < 30 ? 'text-warning' : 'text-nominal')

function Row({ label, children }: { label: string; children: React.ReactNode }) {
  return (
    <div className="grid grid-cols-[9rem_1fr] gap-3 py-1 text-xs">
      <dt className="text-muted">{label}</dt>
      <dd className="min-w-0 break-words text-zinc-800 dark:text-zinc-200">{children}</dd>
    </div>
  )
}

function Cert({ file }: { file: PemFile }) {
  if (!file.present) return <span className="text-muted">none installed</span>
  if (file.error || !file.certificates?.length) return <span className="text-warning">{file.error ?? 'unreadable'}</span>
  return (
    <div className="space-y-2">
      {file.certificates.map(c => (
        <div key={c.sha256}>
          <span className="font-medium">{c.subject}</span>{c.is_ca ? <span className="text-muted"> · CA</span> : null}
          <span className={`ml-2 ${tone(c.days_left)}`}>until {day(c.not_after)} ({Math.round(c.days_left)} days)</span>
          <div className="text-muted">issued by {c.issuer} · serial <span className="font-mono">{c.serial}</span></div>
          {c.sans.length > 0 && <div className="text-muted">names: <span className="font-mono">{c.sans.join(', ')}</span></div>}
          <div className="font-mono text-[10px] text-muted" title="SHA-256 of the certificate">sha256 {c.sha256.slice(0, 32)}…</div>
        </div>
      ))}
    </div>
  )
}

/** What is installed right now, shown where it is replaced. Never shows key bytes: a key is present, of a type, and matches the certificate or not. */
export function InstalledMaterial({ title, set, settings }: { title: string; set?: MaterialSet; settings?: Inventory['settings'] }) {
  if (!set) return null
  const key = set.private_key
  const keyOk = key.present && key.matches_certificate !== false && !key.error
  return (
    <div className="mb-4 rounded-md border border-zinc-200 bg-zinc-50 p-3 dark:border-white/10 dark:bg-white/[0.03]">
      <h3 className="mb-1 flex items-center gap-2 text-xs font-semibold uppercase tracking-wide text-zinc-600 dark:text-zinc-300">
        {keyOk ? <CheckCircle2 size={13} className="text-nominal" /> : <ShieldAlert size={13} className="text-warning" />} {title}
      </h3>
      <dl>
        {settings && (
          <>
            <Row label="PARTNER_NAMESPACE"><span className="font-mono">{settings.partner_namespace || 'not set'}</span></Row>
            <Row label="NAMESPACE_PREFIX"><span className="font-mono">{settings.namespace_prefix || 'not set'}</span></Row>
            <Row label="Issued by">{settings.issued_by}{settings.step_ca_url ? <span className="font-mono text-muted"> · {settings.step_ca_url}</span> : null}</Row>
          </>
        )}
        <Row label="CA root"><Cert file={set.ca_root} /></Row>
        <Row label="Certificate"><Cert file={set.certificate} /></Row>
        <Row label="Private key">
          {!key.present ? <span className="text-muted">none installed</span>
            : key.error ? <span className="text-warning">{key.error}</span>
            : <span>{key.type} · {key.matches_certificate === false ? <span className="text-critical">does NOT match the certificate</span> : key.matches_certificate ? <span className="text-nominal">matches the certificate</span> : 'match not checked'} <span className="text-muted">(never shown)</span></span>}
        </Row>
        <Row label="Files in"><span className="font-mono text-muted">{set.directory}</span></Row>
      </dl>
    </div>
  )
}
