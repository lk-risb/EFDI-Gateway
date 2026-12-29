import { useId, type ReactNode } from 'react'
import { cn } from '@/lib/utils'
import { Help } from './field'

/** An on/off switch with its label at the left. */
export function Toggle({ label, help, more, checked, disabled, onChange, className }: {
  label: string; help?: ReactNode; more?: ReactNode; checked: boolean; disabled?: boolean; onChange: (v: boolean) => void; className?: string
}) {
  const id = useId()
  return (
    <div className={cn('flex items-start gap-3', className)}>
      <button type="button" role="switch" aria-checked={checked} aria-labelledby={id} disabled={disabled} onClick={() => onChange(!checked)}
        className={cn('relative h-6 w-10 shrink-0 rounded-full transition-colors disabled:opacity-50', checked ? 'bg-accent-fill' : 'bg-zinc-400 dark:bg-zinc-600')}>
        <span className={cn('absolute left-0.5 top-0.5 size-5 rounded-full bg-white transition-transform', checked && 'translate-x-4')} />
      </button>
      <div className="min-w-0">
        <p id={id} className="text-sm text-zinc-700 dark:text-zinc-300">{label}</p>
        <Help text={help} more={more} />
      </div>
    </div>
  )
}
