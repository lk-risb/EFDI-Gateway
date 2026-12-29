import { useEffect, useState } from 'react'
import { Plus, Trash2 } from 'lucide-react'

// A comma-separated setting as a list: one row per entry, add and delete, nothing to count commas in.
export function ListEditor({value, onChange, kind, placeholder, disabled}: {
  value: string; onChange: (value: string) => void; kind: 'pairs' | 'items'; placeholder?: [string, string]; disabled: boolean
}) {
  const split = (text: string) => text.split(',').map(item => item.trim()).filter(Boolean).map(item => kind === 'pairs'
    ? (([a, ...rest]) => [a, rest.join('=')])(item.split('=')) : [item])
  const join = (rows: string[][]) => rows.filter(r => r[0]?.trim()).map(r => kind === 'pairs' ? `${r[0].trim()}=${(r[1] ?? '').trim()}` : r[0].trim()).join(',')
  const [rows, setRows] = useState<string[][]>(() => split(value))
  useEffect(() => { if (join(rows) !== value) setRows(split(value)) }, [value])   // eslint-disable-line react-hooks/exhaustive-deps
  function update(next: string[][]) { setRows(next); onChange(join(next)) }
  const input = 'w-full rounded-md border border-zinc-300 bg-zinc-100 px-2.5 py-1.5 font-mono text-xs text-zinc-900 focus:outline-none focus:ring-2 focus:ring-accent-ring disabled:opacity-50 dark:border-white/10 dark:bg-hud-2 dark:text-white'
  return (
    <div className="space-y-1.5">
      {rows.length === 0 && <p className="text-[11px] text-muted">None.</p>}
      {rows.map((row, i) => (
        <div key={i} className="flex items-center gap-1.5">
          <input autoComplete="off" disabled={disabled} className={input} value={row[0] ?? ''} placeholder={placeholder?.[0]} aria-label={`${placeholder?.[0] ?? 'Entry'} ${i + 1}`}
                 onChange={e => update(rows.map((r, j) => j === i ? [e.target.value, ...r.slice(1)] : r))} />
          {kind === 'pairs' && <>
            <span className="text-muted">=</span>
            <input autoComplete="off" disabled={disabled} className={input} value={row[1] ?? ''} placeholder={placeholder?.[1]} aria-label={`${placeholder?.[1] ?? 'Value'} ${i + 1}`}
                   onChange={e => update(rows.map((r, j) => j === i ? [r[0] ?? '', e.target.value] : r))} />
          </>}
          <button type="button" disabled={disabled} title="Delete" aria-label={`Delete entry ${i + 1}`} onClick={() => update(rows.filter((_, j) => j !== i))}
                  className="flex size-7 shrink-0 items-center justify-center rounded-md text-muted hover:text-critical disabled:opacity-50"><Trash2 size={13} /></button>
        </div>
      ))}
      <button type="button" disabled={disabled} onClick={() => setRows([...rows, kind === 'pairs' ? ['', ''] : ['']])}
              className="flex min-h-6 items-center gap-1.5 text-xs text-link hover:underline disabled:opacity-50"><Plus size={12} /> Add</button>
    </div>
  )
}
