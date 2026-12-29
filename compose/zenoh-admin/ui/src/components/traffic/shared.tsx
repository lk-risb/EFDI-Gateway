import { Card, CardHeader } from '@/components/ui/card'


export function Panel({ title, note, children }: { title: string; note?: React.ReactNode; children: React.ReactNode }) {
  return (
    <Card className="mb-5 overflow-hidden">
      <CardHeader title={title}>{note && <div className="text-xs text-muted">{note}</div>}</CardHeader>
      {children}
    </Card>
  )
}

export function Bars({ values, label, small = false }: { values: number[]; label: string; small?: boolean }) {
  const top = Math.max(1, ...values)
  return (
    <div role="img" aria-label={label} className={`flex ${small ? 'h-6' : 'h-24'} items-end gap-px`}>
      {values.map((v, i) => (
        <div key={i} title={String(v)} className="flex-1 rounded-sm bg-[#004990]" style={{ height: `${Math.max(v > 0 ? 3 : 0, (v / top) * 100)}%` }} />
      ))}
    </div>
  )
}

export function Stat({ label, value, sub }: { label: string; value: string; sub?: string }) {
  return (
    <div className="min-w-[8rem] flex-1 border-r border-zinc-200 px-3 py-2 last:border-0 dark:border-white/10">
      <div className="text-[10px] uppercase text-muted">{label}</div>
      <div className="text-lg font-semibold tabular-nums">{value}</div>
      {sub && <div className="text-[11px] text-muted">{sub}</div>}
    </div>
  )
}

