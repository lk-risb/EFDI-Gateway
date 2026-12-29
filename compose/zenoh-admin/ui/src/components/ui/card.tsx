import type { ReactNode } from 'react'
import { cn } from '@/lib/utils'

/**
 * One panel of a page. With `title` it draws the heading strip (action at its right) and pads the body; `flush` leaves the body unpadded
 * for a list or a table. Without `title` it is a bare box and `className` carries the padding.
 */
export function Card({ title, icon, action, description, flush = false, id, className, children }: {
  title?: ReactNode; icon?: ReactNode; action?: ReactNode; description?: ReactNode; flush?: boolean; id?: string; className?: string; children: ReactNode
}) {
  return (
    <section id={id} className={cn('hud-glass relative min-w-0 border border-zinc-200 dark:border-white/10', title === undefined && 'p-5', className)}>
      {title === undefined ? children : (
        <>
          <header className="flex flex-wrap items-center justify-between gap-x-3 gap-y-1 border-b border-zinc-200 px-4 py-2.5 dark:border-white/10">
            <div className="min-w-0">
              <h2 className="flex items-center gap-2 text-sm font-semibold">{icon && <span className="text-link" aria-hidden="true">{icon}</span>}{title}</h2>
              {description && <p className="mt-0.5 text-xs text-muted">{description}</p>}
            </div>
            {action && <div className="shrink-0">{action}</div>}
          </header>
          <div className={flush ? undefined : 'p-4'}>{children}</div>
        </>
      )}
    </section>
  )
}

/** The title of a bare panel: text under it, a button or a state at its right. */
export function CardHeader({ title, action, children }: { title: ReactNode; action?: ReactNode; children?: ReactNode }) {
  return (
    <header className="mb-4 flex flex-wrap items-start justify-between gap-3 border-b border-zinc-200 pb-4 dark:border-white/10">
      <div className="min-w-[min(100%,14rem)] flex-1 space-y-1">
        <h3 className="flex items-center gap-2 text-sm font-semibold">{title}</h3>
        {children}
      </div>
      {action && <div>{action}</div>}
    </header>
  )
}
