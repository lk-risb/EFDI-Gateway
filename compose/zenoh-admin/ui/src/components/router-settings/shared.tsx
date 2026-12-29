import { useEffect, useState } from 'react'
import { inputClass } from '@/components/ui/field'
import type { ConfigFields } from '@/lib/topology'

export type SetField = <K extends keyof ConfigFields>(key: K, value: ConfigFields[K]) => void
export type TabProps = { fields: ConfigFields; set: SetField; canWrite: boolean }

export const mono = `${inputClass} font-mono`

const lines = (text: string) => text.split('\n').map((line) => line.trim()).filter(Boolean)

/** One entry per line. The box keeps what is typed (Enter, spaces); the list gets the cleaned lines. Extra props come from <Field>. */
export function LineList({ value, onChange, ...props }: Omit<React.TextareaHTMLAttributes<HTMLTextAreaElement>, 'value' | 'onChange'> & { value: string[]; onChange: (next: string[]) => void }) {
  const [text, setText] = useState(value.join('\n'))
  useEffect(() => {
    setText((typed) => (JSON.stringify(lines(typed)) === JSON.stringify(value) ? typed : value.join('\n')))
  }, [value])
  return <textarea {...props} className={mono} value={text} onChange={(e) => { setText(e.target.value); onChange(lines(e.target.value)) }} />
}
