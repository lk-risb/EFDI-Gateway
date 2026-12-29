import {cn} from '@/lib/utils'
import {Card} from '@/components/ui/card'
import {useState} from 'react'
import {ChevronRight, Radio} from 'lucide-react'
import {Empty, formatBytes} from './figures'

export interface PeerInfo {
  zid: string
  whatami: string
  link_count: number | null
}

export interface DataStatsSnapshot {
  bytes_in: number
  bytes_out: number
  frames_in: number
  frames_out: number
  since: number
}

const WHATAMI_LABEL: Record<string, string> = {
  router: 'Router', peer: 'Peer', client: 'Client',
}

export function PeerList({ peers }: { peers: PeerInfo[] }) {
  return (
    <Card title="Connected routers" flush>
      {peers.length === 0 ? (
        <div className="p-3"><Empty text="no peer links reported" /></div>
      ) : (
        <ul className="max-h-72 divide-y divide-zinc-200 overflow-auto dark:divide-white/10">
          {peers.map(p => (
            <li key={p.zid} className="flex items-center gap-3 px-4 py-2 text-sm">
              <Radio size={12} className="text-sky-500 shrink-0" />
              <span className="min-w-0 flex-1 truncate font-mono text-xs text-zinc-700 dark:text-zinc-300">{p.zid}</span>
              <span className="shrink-0 rounded-md border border-zinc-300 bg-zinc-100 px-1.5 py-0.5 text-[10px] font-semibold text-muted dark:border-zinc-700 dark:bg-zinc-400/10">
                {WHATAMI_LABEL[p.whatami] ?? p.whatami}
              </span>
              {p.link_count !== null && (
                <span className="w-14 shrink-0 text-right text-xs text-muted">{p.link_count} link{p.link_count === 1 ? '' : 's'}</span>
              )}
            </li>
          ))}
        </ul>
      )}
    </Card>
  )
}

// Group a key expression at the first normalized domain segment. This works
// with any deployment prefix and partner-namespace depth.
function groupTopic(keyExpr: string): { group: string; rest: string } {
  if (keyExpr.startsWith('@/')) return { group: 'ADMIN', rest: keyExpr }
  const parts = keyExpr.split('/')
  const domainIndex = parts.findIndex(part => ['air', 'land', 'sea', 'space', 'env'].includes(part))
  if (domainIndex >= 0) {
    return {
      group: parts[domainIndex].toUpperCase(),
      rest: parts.slice(domainIndex).join('/'),
    }
  }
  return { group: 'OTHER', rest: keyExpr }
}

const GROUP_COLORS: Record<string, string> = {
  AIR: 'text-sky-800 dark:text-sky-400 bg-sky-100 dark:bg-sky-400/10 border-sky-300 dark:border-sky-800',
  LAND: 'text-emerald-800 dark:text-emerald-300 bg-green-100 dark:bg-green-400/10 border-green-300 dark:border-green-800',
  SEA: 'text-cyan-800 dark:text-cyan-400 bg-cyan-100 dark:bg-cyan-400/10 border-cyan-300 dark:border-cyan-800',
  SPACE: 'text-purple-800 dark:text-purple-400 bg-purple-100 dark:bg-purple-400/10 border-purple-300 dark:border-purple-800',
  ENV: 'text-amber-900 dark:text-amber-300 bg-amber-100 dark:bg-amber-400/10 border-amber-300 dark:border-amber-800',
}

function groupTopics(items: string[]): { group: string; items: string[] }[] {
  const map = new Map<string, string[]>()
  for (const item of items) {
    const { group, rest } = groupTopic(item)
    if (!map.has(group)) map.set(group, [])
    map.get(group)!.push(rest)
  }
  return Array.from(map.entries())
    .map(([group, items]) => ({ group, items: items.sort() }))
    .sort((a, b) => b.items.length - a.items.length)
}

export function TopicTree({ label, items }: { label: string; items: string[] }) {
  const [expanded, setExpanded] = useState<Set<string>>(new Set())

  function toggle(group: string) {
    setExpanded(s => {
      const next = new Set(s)
      if (next.has(group)) next.delete(group); else next.add(group)
      return next
    })
  }

  return (
    <Card title={`${label} (${items.length})`}>
      {items.length === 0 ? (
        <Empty text="none" />
      ) : (
        <div className="max-h-64 space-y-0.5 overflow-auto">
          {groupTopics(items).map(({ group, items: groupItems }) => {
            const isOpen = expanded.has(group)
            const colorClass = GROUP_COLORS[group] ?? 'text-muted bg-zinc-200 dark:bg-zinc-400/10 border-zinc-300 dark:border-zinc-700'
            return (
              <div key={group}>
                <button onClick={() => toggle(group)}
                  className="flex items-center gap-2 w-full text-left px-2 py-1 rounded-md hover:bg-zinc-200/50 dark:hover:bg-white/[0.05] transition-colors">
                  <ChevronRight size={12} className={cn('text-muted transition-transform shrink-0', isOpen && 'rotate-90')} />
                  <span className={cn('text-xs font-semibold px-1.5 py-0.5 rounded-md border shrink-0', colorClass)}>{group}</span>
                  <span className="text-xs text-muted">{groupItems.length}</span>
                </button>
                {isOpen && (
                  <div className="ml-6 space-y-0.5 mt-1 mb-1">
                    {groupItems.map(item => (
                      <p key={item} className="text-xs font-mono text-muted truncate">{item || '**'}</p>
                    ))}
                  </div>
                )}
              </div>
            )
          })}
        </div>
      )}
    </Card>
  )
}

export function DataVolumeTable({ label, snapshots }: { label: string; snapshots: Record<string, DataStatsSnapshot> }) {
  const rows = Object.entries(snapshots).sort((a, b) => a[0].localeCompare(b[0]))
  return (
    <Card title={label} flush>
      {rows.length === 0 ? (
        <div className="p-3"><Empty text="no data recorded yet" /></div>
      ) : (
        <ul className="max-h-64 divide-y divide-zinc-200 overflow-auto dark:divide-white/10">
          {rows.map(([key, snap]) => {
            const bytes = snap.bytes_in || snap.bytes_out
            const frames = snap.frames_in || snap.frames_out
            return (
              <li key={key} className="flex items-center justify-between gap-3 px-4 py-2 text-sm">
                <span className="truncate font-mono text-xs text-zinc-700 dark:text-zinc-300">{key}</span>
                <span className="shrink-0 text-xs text-muted">{frames.toLocaleString()} msgs · {formatBytes(bytes)}</span>
              </li>
            )
          })}
        </ul>
      )}
    </Card>
  )
}

