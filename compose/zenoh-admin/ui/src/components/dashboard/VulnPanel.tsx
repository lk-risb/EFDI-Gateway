import {cn} from '@/lib/utils'
import {Card} from '@/components/ui/card'
import {useState} from 'react'
import {Empty} from './figures'

export interface VulnReport {
  available: boolean
  running: boolean
  scanned_at: number | null
  trivy: string | null
  error: string | null
  targets: { kind: string; name: string; critical: number; high: number; error: string | null }[]
  findings: { id: string; severity: string; package: string; installed: string; fixed: string; target: string; title: string }[]
}

// Trivy findings for the images and dependencies this pod runs. Report only: nothing is stopped or blocked from here.
export function VulnPanel({ report, canScan, onScan }: { report: VulnReport; canScan: boolean; onScan: () => void }) {
  const [all, setAll] = useState(false)
  const critical = report.targets.reduce((n, t) => n + t.critical, 0)
  const high = report.targets.reduce((n, t) => n + t.high, 0)
  const shown = all ? report.findings : report.findings.slice(0, 6)
  const when = report.scanned_at ? new Date(report.scanned_at * 1000).toLocaleString() : 'never'
  return (
    <Card
      id="vulnerabilities"
      title="Vulnerabilities"
      flush
      action={canScan && report.available && (
        <button onClick={onScan} disabled={report.running} className="text-xs text-link hover:underline disabled:opacity-50 disabled:no-underline">
          {report.running ? 'Scanning…' : 'Scan now'}
        </button>
      )}
    >
      {!report.available ? (
        <div className="p-3"><Empty text={report.error ?? 'Trivy is not installed on the host, so no scan can run.'} /></div>
      ) : (
        <>
          <div className="flex flex-wrap items-center gap-x-5 gap-y-1 border-b border-zinc-200 px-4 py-2 text-xs text-muted dark:border-white/10">
            <span className={critical ? 'font-medium text-critical' : ''}>{critical} critical</span>
            <span className={high ? 'font-medium text-warning' : ''}>{high} high</span>
            <span>last scan: {when}</span>
            {report.error && <span className="text-critical">{report.error}</span>}
          </div>
          <ul className="divide-y divide-zinc-200 dark:divide-white/10">
            {report.targets.map(t => (
              <li key={`${t.kind}${t.name}`} className="flex items-center gap-3 px-4 py-2 text-sm">
                <span className={cn('size-2 shrink-0 rounded-full', t.error ? 'bg-zinc-400' : t.critical ? 'bg-red-500' : t.high ? 'bg-yellow-500' : 'bg-green-500')} />
                <span className="min-w-0 flex-1 truncate font-mono text-xs text-zinc-700 dark:text-zinc-300">{t.name}</span>
                <span className="shrink-0 text-xs text-muted">{t.error ? `scan failed: ${t.error}` : `${t.critical} critical · ${t.high} high`}</span>
              </li>
            ))}
          </ul>
          {shown.length > 0 && (
            <div className="border-t border-zinc-200 dark:border-white/10">
              <ul className="max-h-72 divide-y divide-zinc-200 overflow-auto dark:divide-white/10">
                {shown.map((f, i) => (
                  <li key={`${f.target}${f.id}${f.package}${i}`} className="px-4 py-2 text-xs">
                    <div className="flex items-center gap-2">
                      <span className={cn('shrink-0 font-semibold', f.severity === 'CRITICAL' ? 'text-critical' : 'text-warning')}>{f.severity}</span>
                      <span className="font-mono text-zinc-800 dark:text-zinc-200">{f.id}</span>
                      <span className="min-w-0 flex-1 truncate text-muted">{f.package} {f.installed}{f.fixed ? ` → ${f.fixed}` : ' (no fix yet)'}</span>
                    </div>
                    <p className="mt-0.5 truncate text-muted" title={f.title}>{f.target}: {f.title}</p>
                  </li>
                ))}
              </ul>
              {report.findings.length > 6 && (
                <button onClick={() => setAll(v => !v)} className="w-full border-t border-zinc-200 px-4 py-1.5 text-left text-xs text-link hover:underline dark:border-white/10">
                  {all ? 'Show fewer' : `Show all ${report.findings.length}`}
                </button>
              )}
            </div>
          )}
        </>
      )}
    </Card>
  )
}

