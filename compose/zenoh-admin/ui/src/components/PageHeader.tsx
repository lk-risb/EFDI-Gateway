import { useRouterState } from '@tanstack/react-router'
import { countText } from '@/lib/count'
import { pageTitle } from '@/lib/nav'

interface PageHeaderProps {
  /** How many of what the page lists, the label in the plural. */
  count?: number
  countLabel?: string
  actions?: React.ReactNode
}

/** The title is the page's name in the navigation table (lib/nav.ts), so sidebar, heading and browser tab say the same. */
export function PageHeader({ count, countLabel = '', actions }: PageHeaderProps) {
  const title = pageTitle(useRouterState({ select: s => s.location.pathname }))
  return (
    <div className="mb-6 flex flex-wrap items-end justify-between gap-3">
      <div className="flex items-baseline gap-3">
        <h1 className="text-2xl font-semibold tracking-tight">{title}</h1>
        {count !== undefined && <span className="text-xs text-muted">{countText(count, countLabel)}</span>}
      </div>
      {actions && <div className="flex flex-wrap items-center gap-2">{actions}</div>}
    </div>
  )
}
