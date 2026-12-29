import type { ButtonHTMLAttributes } from 'react'
import { cn } from '@/lib/utils'

const LOOK = {
  primary: 'bg-accent-fill px-4 py-2 text-accent-text hover:bg-accent-fill-hover',
  secondary: 'border border-zinc-300 px-3 py-2 text-zinc-700 hover:border-accent-ring hover:text-zinc-900 dark:border-white/15 dark:text-zinc-300 dark:hover:text-white',
  danger: 'border border-critical-border px-3 py-2 text-critical hover:bg-critical-surface',
  link: 'text-link hover:underline',
}
const SIZE = { md: 'text-sm', sm: 'text-xs' }

export type ButtonProps = ButtonHTMLAttributes<HTMLButtonElement> & { variant?: keyof typeof LOOK; size?: keyof typeof SIZE }

/** `type` is "button" unless said otherwise, so a button inside a form does not submit it by accident. */
export function Button({ variant = 'secondary', size = 'md', className, type = 'button', ...props }: ButtonProps) {
  return <button type={type} className={cn('inline-flex min-h-6 items-center justify-center gap-2 rounded-md transition-colors disabled:cursor-not-allowed disabled:opacity-50', LOOK[variant], SIZE[size], className)} {...props} />
}
