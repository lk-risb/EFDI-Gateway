import { useState, type ReactNode } from 'react'
import { ConfirmDialog } from '@/components/ui/dialog'

/** `run` holds the values of the moment of the click; what it throws is shown in the dialog. */
export interface Ask { title: string; label: string; danger?: boolean; body?: ReactNode; run: () => unknown }

export function useConfirm() {
  const [ask, setAsk] = useState<Ask | null>(null)
  const dialog = ask && (
    <ConfirmDialog title={ask.title} confirmLabel={ask.label} danger={ask.danger} onConfirm={ask.run} onClose={() => setAsk(null)}>{ask.body}</ConfirmDialog>
  )
  return [dialog, setAsk] as const
}
