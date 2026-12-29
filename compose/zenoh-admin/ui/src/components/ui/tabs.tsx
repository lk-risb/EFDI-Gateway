import { useId, useState, type KeyboardEvent, type ReactNode } from 'react'
import { cn } from '@/lib/utils'

export interface Tab { id: string; label: string; content: ReactNode }

/** Every panel stays mounted (hidden), so a tab change loses nothing that was typed. Arrow keys, Home and End move between tabs. */
export function Tabs({ label, tabs, initial }: { label: string; tabs: Tab[]; initial?: string }) {
  const prefix = useId()
  const [active, setActive] = useState(tabs.some(t => t.id === initial) ? initial! : tabs[0].id)
  function move(event: KeyboardEvent<HTMLDivElement>) {
    const at = tabs.findIndex(t => t.id === active)
    const next = { ArrowRight: at + 1, ArrowLeft: at - 1, Home: 0, End: tabs.length - 1 }[event.key]
    if (next === undefined) return
    event.preventDefault()
    const tab = tabs[(next + tabs.length) % tabs.length]
    setActive(tab.id)
    document.getElementById(`${prefix}tab-${tab.id}`)?.focus()
  }
  return (
    <div>
      <div role="tablist" aria-label={label} onKeyDown={move} className="mb-4 flex flex-wrap gap-1 border-b border-zinc-200 dark:border-white/10">
        {tabs.map(t => (
          <button key={t.id} type="button" role="tab" id={`${prefix}tab-${t.id}`} aria-controls={`${prefix}panel-${t.id}`} aria-selected={active === t.id}
            tabIndex={active === t.id ? 0 : -1} onClick={() => setActive(t.id)}
            className={cn('-mb-px border-b-2 px-3 py-2 text-sm', active === t.id ? 'border-accent-ring font-medium text-zinc-900 dark:text-white' : 'border-transparent text-muted hover:text-zinc-900 dark:hover:text-white')}>
            {t.label}
          </button>
        ))}
      </div>
      {tabs.map(t => (
        <div key={t.id} role="tabpanel" id={`${prefix}panel-${t.id}`} aria-labelledby={`${prefix}tab-${t.id}`} hidden={active !== t.id}>{t.content}</div>
      ))}
    </div>
  )
}
