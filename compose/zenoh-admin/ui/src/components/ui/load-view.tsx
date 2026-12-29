import type { ReactNode } from 'react'
import { phase, type Load } from '@/lib/load'
import { Skeleton } from '@/components/Skeleton'
import { Button } from './button'

export const clockTime = (ms: number) => new Date(ms).toLocaleTimeString([], { hour: '2-digit', minute: '2-digit' })

/** One load state for a page or a card: loading, error with Retry, empty, data, and "not updated since" over data that no longer refreshes. */
export function LoadView<T>({ load, onRetry, isEmpty, empty, skeleton, children }: {
  load: Load<T>; onRetry: () => void; isEmpty?: (data: T) => boolean; empty?: ReactNode; skeleton?: ReactNode; children: (data: T) => ReactNode
}) {
  const now = phase(load, isEmpty)
  if (now === 'loading') return <div aria-busy="true" aria-label="Loading">{skeleton ?? <Skeleton className="h-16 w-full" />}</div>
  if (now === 'error') {
    return (
      <div role="alert" className="flex flex-wrap items-center gap-3 rounded-md border border-critical-border bg-critical-surface px-3 py-2 text-sm">
        <span className="min-w-0 flex-1 break-words">{load.error}</span>
        <Button size="sm" onClick={onRetry}>Retry</Button>
      </div>
    )
  }
  return (
    <>
      {now === 'stale' && (
        <p className="m-2 flex flex-wrap items-center gap-3 text-xs text-warning">
          <span>Not updated since {clockTime(load.updatedAt!)}. {load.error}</span>
          <Button size="sm" onClick={onRetry}>Retry</Button>
        </p>
      )}
      {now === 'empty' || (now === 'stale' && isEmpty?.(load.data as T)) ? <p className="px-4 py-3 text-sm text-muted">{empty ?? 'Nothing here yet.'}</p> : children(load.data as T)}
    </>
  )
}
