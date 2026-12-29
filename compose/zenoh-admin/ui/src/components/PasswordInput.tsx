import { useId, useState, type InputHTMLAttributes } from 'react'
import { Eye, EyeOff } from 'lucide-react'
import { cn } from '@/lib/utils'

type PasswordInputProps = Omit<InputHTMLAttributes<HTMLInputElement>, 'type'> & {
  /** Draws a label above. Do not wrap a PasswordInput in <Field>: the show button would become part of the name. */
  label?: string
}

export function PasswordInput({ className, disabled, label, id, ...props }: PasswordInputProps) {
  const own = useId()
  const [revealed, setRevealed] = useState(false)
  const show = revealed ? 'Hide password' : 'Show password'
  const input = <div className="relative w-full">
    <input {...props} id={id ?? own} type={revealed ? 'text' : 'password'} disabled={disabled} className={cn(className, 'pr-10')} />
    <button type="button" onClick={() => setRevealed((value) => !value)} disabled={disabled} aria-label={show} aria-pressed={revealed} title={show} className="absolute inset-y-0 right-0 flex w-10 items-center justify-center rounded-r-md text-muted transition-colors hover:text-zinc-900 focus:outline-none focus:ring-2 focus:ring-inset focus:ring-accent-ring disabled:cursor-not-allowed disabled:opacity-50 dark:hover:text-white">
      {revealed ? <EyeOff size={16} aria-hidden="true" /> : <Eye size={16} aria-hidden="true" />}
    </button>
  </div>
  if (!label) return input
  return <div className="space-y-1">
    <label htmlFor={id ?? own} className="block text-sm text-zinc-700 dark:text-zinc-300">{label}</label>
    {input}
  </div>
}
