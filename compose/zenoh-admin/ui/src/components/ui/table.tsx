import type { ReactNode } from 'react'
import { cn } from '@/lib/utils'

/** A wide table scrolls inside this box, never the page. `label` names the box for keyboard and screen reader users. */
export function TableWrap({ label, className, children }: { label: string; className?: string; children: ReactNode }) {
  return <div role="region" aria-label={label} tabIndex={0} className={cn('relative max-w-full overflow-x-auto', className)}>{children}</div>
}
