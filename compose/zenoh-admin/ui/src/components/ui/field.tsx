import { useId, type ReactNode } from 'react'
import { cn } from '@/lib/utils'

export const inputClass = 'block w-full min-w-0 rounded-md border border-zinc-300 bg-zinc-100 px-3 py-2 text-sm text-zinc-900 placeholder:text-zinc-500 disabled:opacity-50 dark:border-white/10 dark:bg-hud-2 dark:text-white dark:placeholder:text-zinc-400'

/** Long help, closed until asked for. */
export function Help({ id, text, more }: { id?: string; text?: ReactNode; more?: ReactNode }) {
  return (
    <>
      {text && <p id={id} className="text-xs text-muted">{text}</p>}
      {more && (
        <details className="text-xs text-muted">
          <summary className="min-h-6 w-fit cursor-pointer py-1 text-link">More</summary>
          <p className="pb-1">{more}</p>
        </details>
      )}
    </>
  )
}

/**
 * The label wraps ONE control, which gets its name from it. `help` is one short line, `more` the rest. For a group of controls use
 * <FieldGroup>: a click on a wrapping label presses the first button inside it.
 */
export function Field({ label, help, more, className, children }: { label: ReactNode; help?: ReactNode; more?: ReactNode; className?: string; children: ReactNode }) {
  return (
    <div className={cn('min-w-0 space-y-1', className)}>
      <label className="block space-y-1 text-sm text-zinc-700 dark:text-zinc-300">
        <span className="block">{label}</span>
        {children}
      </label>
      <Help text={help} more={more} />
    </div>
  )
}

export function FieldGroup({ legend, help, more, children }: { legend: ReactNode; help?: ReactNode; more?: ReactNode; children: ReactNode }) {
  const id = useId()
  return (
    <fieldset className="min-w-0 space-y-2" aria-describedby={help ? id : undefined}>
      <legend className="mb-1 text-sm text-zinc-700 dark:text-zinc-300">{legend}</legend>
      {children}
      <Help id={id} text={help} more={more} />
    </fieldset>
  )
}
