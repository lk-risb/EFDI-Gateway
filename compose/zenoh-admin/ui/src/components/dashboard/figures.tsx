import type {LucideIcon} from 'lucide-react'
import {cn} from '@/lib/utils'
import {Skeleton} from '@/components/Skeleton'

type Tone = 'ok' | 'warn' | 'critical'
const toneText: Record<Tone, string> = {
  ok: 'text-zinc-900 dark:text-zinc-100',
  warn: 'text-warning',
  critical: 'text-critical',
}

export interface Stat { label: string; value: string; tone?: Tone; icon?: LucideIcon }

// Several figures in one bordered strip: small muted label over the value, hairlines between the cells.
export function StatStrip({ stats, loading = 0 }: { stats?: Stat[]; loading?: number }) {
  const cells = stats ?? Array.from({ length: loading }, () => null)
  return (
    <div className="mb-4 grid grid-cols-[repeat(auto-fit,minmax(10.5rem,1fr))] gap-px overflow-hidden rounded-lg border border-zinc-200 bg-zinc-200 dark:border-white/10 dark:bg-white/10">
      {cells.map((stat, i) => (
        <div key={stat?.label ?? i} className="min-w-0 bg-white px-4 py-2.5 dark:bg-hud-1">
          {stat ? (
            <div className="flex items-center gap-3">
              {stat.icon && (
                <span className="flex size-8 shrink-0 items-center justify-center rounded-md border border-zinc-200 bg-zinc-100 dark:border-white/10 dark:bg-white/[0.05]">
                  <stat.icon size={16} className={stat.tone && stat.tone !== 'ok' ? toneText[stat.tone] : 'text-muted'} />
                </span>
              )}
              <div className="min-w-0">
                <p className="text-xs text-muted">{stat.label}</p>
                <p title={stat.value} className={cn('mt-0.5 break-words text-sm font-medium', toneText[stat.tone ?? 'ok'])}>{stat.value}</p>
              </div>
            </div>
          ) : (
            <><Skeleton className="h-2.5 w-10" /><Skeleton className="mt-2 h-3.5 w-20" /></>
          )}
        </div>
      ))}
    </div>
  )
}

export const Empty = ({ text }: { text: string }) => <p className="px-1 py-1 text-xs text-muted">{text}</p>

export function formatBytes(bytes: number): string {
  if (bytes < 1024) return `${bytes} B`
  if (bytes < 1024 ** 2) return `${(bytes / 1024).toFixed(1)} KB`
  if (bytes < 1024 ** 3) return `${(bytes / 1024 ** 2).toFixed(1)} MB`
  return `${(bytes / 1024 ** 3).toFixed(2)} GB`
}

