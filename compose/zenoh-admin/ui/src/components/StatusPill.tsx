import { AlertTriangle, CheckCircle2, HelpCircle, XCircle } from 'lucide-react'

const LOOK = {
  ok: [CheckCircle2, 'border-nominal-border bg-nominal-surface text-nominal'],
  warn: [AlertTriangle, 'border-warning-border bg-warning-surface text-warning'],
  bad: [XCircle, 'border-critical-border bg-critical-surface text-critical'],
  neutral: [HelpCircle, 'border-zinc-300 text-zinc-600 dark:border-white/10 dark:text-zinc-400'],
} as const

/** A state in one or two words. The icon says the same as the colour; `neutral` is a fact that is neither good nor bad. */
export function StatusPill({ text, tone }: { text: string; tone: keyof typeof LOOK }) {
  const [Icon, colours] = LOOK[tone]
  return (
    <span className={`inline-flex h-6 items-center gap-1.5 rounded-md border px-2.5 font-mono text-[11px] whitespace-nowrap uppercase ${colours}`}>
      <Icon size={13} aria-hidden="true" />
      {text}
    </span>
  )
}
