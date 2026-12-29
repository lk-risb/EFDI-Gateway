import { TableWrap } from '@/components/ui/table'
import {StatusPill} from '@/components/StatusPill'
import type {C2Counter, TopologyNode} from '@/lib/topology'

const units = ['B', 'KB', 'MB', 'GB']

function size(bytes: number): string {
  let value = bytes
  let unit = 0
  while (value >= 1024 && unit < units.length - 1) {
    value /= 1024
    unit += 1
  }
  return `${value >= 10 || unit === 0 ? Math.round(value) : value.toFixed(1)} ${units[unit]}`
}

const rate = (bytesPerSecond: number) => `${size(bytesPerSecond)}/s`

function Dot({ on }: { on: boolean }) {
  return <span className={`inline-block size-2 rounded-full ${on ? 'bg-green-500' : 'bg-zinc-400'}`} />
}

function Flow({ label, counter }: { label: string; counter: C2Counter }) {
  return (
    <div className="rounded-md border border-zinc-200 p-3 dark:border-white/10">
      <p className="text-[11px] uppercase tracking-wider text-muted">{label}</p>
      <p className="mt-1 font-mono text-lg text-zinc-900 dark:text-zinc-100">{rate(counter.bytes_per_s)}</p>
      <p className="mt-1 text-[11px] text-muted">{counter.frames.toLocaleString()} messages · {size(counter.bytes)} since the services started</p>
    </div>
  )
}

/** What is connected further downstream of the selected card: C2 traffic for the gateway and the C2 cards, UDP streams for an edge router. */
export function DownstreamCard({ node, nodes }: { node: TopologyNode; nodes: TopologyNode[] }) {
  const shell = (title: string, children: React.ReactNode) => (
    <div className="hud-card hud-glass border border-zinc-200 p-4 dark:border-white/10 lg:col-span-2">
      <h3 className="mb-3 text-sm font-semibold text-zinc-900 dark:text-zinc-100">{title}</h3>
      {children}
    </div>
  )

  if (node.c2) {
    const c2 = node.c2
    return shell(`${c2.title}${node.host && node.host !== c2.title ? ` · ${node.host}` : ''}`, (
      <>
        <div className="grid gap-3 sm:grid-cols-2">
          <Flow label={`Push · EFDI → ${c2.title}`} counter={c2.push} />
          <Flow label={`Pull · ${c2.title} → EFDI`} counter={c2.pull} />
        </div>
        <div className="mt-3 flex flex-wrap gap-2">
          {c2.services.map(service => (
            <span key={service.name} className="flex items-center gap-1.5 rounded-md border border-zinc-200 px-2 py-1 font-mono text-[11px] text-zinc-600 dark:border-white/10 dark:text-zinc-300">
              <Dot on={service.running} /> {service.name} <span className="text-muted">{service.direction}</span>
            </span>
          ))}
        </div>
      </>
    ))
  }

  if (node.layer === 'gateway') {
    const c2 = nodes.filter(item => item.c2)
    const edges = nodes.filter(item => item.layer === 'edge')
    return shell('Connected downstream', (
      <>
        <p className="mb-3 text-sm text-muted">{edges.length} edge router{edges.length === 1 ? '' : 's'} connected in, {c2.length} C2 system{c2.length === 1 ? '' : 's'} fed.</p>
        {c2.length === 0 ? <p className="text-sm text-muted">No TAK Server or SitaWare service is configured on this pod.</p> : c2.map(item => (
          <div key={item.namespace} className="mb-2 flex flex-wrap items-center justify-between gap-2 rounded-md border border-zinc-200 p-3 last:mb-0 dark:border-white/10">
            <span className="flex items-center gap-2 text-sm font-medium"><Dot on={item.online} /> {item.c2!.title}{item.host && item.host !== item.c2!.title ? <span className="font-mono text-xs text-muted">{item.host}</span> : null}</span>
            <span className="font-mono text-xs text-muted">push {rate(item.c2!.push.bytes_per_s)} · pull {rate(item.c2!.pull.bytes_per_s)}</span>
          </div>
        ))}
      </>
    ))
  }

  if (node.layer === 'edge') {
    const report = node.streams
    return shell('UDP streams into this edge router', !report ? (
      <p className="text-sm text-muted">No stream report yet. The edge UDP dump port reports every 10 s while datagrams arrive; an edge router on an older version does not report.</p>
    ) : (
      <>
        <div className="mb-3 flex flex-wrap items-center gap-2 text-sm text-muted">
          {report.port ? <span>dump port <span className="font-mono">{report.port}</span></span> : null}
          <StatusPill text={report.active ? 'receiving' : report.reporting ? 'idle' : `no report for ${Math.round(report.age_s)} s`} tone={report.active ? 'ok' : report.reporting ? 'neutral' : 'warn'} />
          <span className="text-[11px]">agent reported, not signed</span>
        </div>
        {report.streams.length === 0 ? <p className="text-sm text-muted">No datagram received yet.</p> : (
          <TableWrap label="UDP streams">
          <table className="w-full min-w-[26rem] text-left text-sm">
            <thead className="text-[11px] uppercase tracking-wider text-muted">
              <tr><th className="py-1 font-normal">Type</th><th className="font-normal">Source</th><th className="font-normal">Datagrams</th><th className="font-normal">Data</th><th className="font-normal">Rate</th></tr>
            </thead>
            <tbody className="font-mono text-xs text-zinc-800 dark:text-zinc-200">
              {report.streams.map(stream => (
                <tr key={`${stream.label}-${stream.source}`} className="border-t border-zinc-200 dark:border-white/10">
                  <td className="py-1.5 uppercase">{stream.label}</td><td>{stream.source}</td><td>{stream.datagrams.toLocaleString()}</td><td>{size(stream.bytes)}</td><td>{rate(stream.bytes_per_s)}</td>
                </tr>
              ))}
            </tbody>
          </table>
          </TableWrap>
        )}
      </>
    ))
  }

  return null
}
