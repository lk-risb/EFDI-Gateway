import { useId, useLayoutEffect, useRef, useState, type ReactNode } from 'react'
import { X } from 'lucide-react'
import { errorMessage } from '@/lib/api'
import { cn } from '@/lib/utils'
import { Button } from './button'

/**
 * A modal dialog on <dialog>.showModal(): the page behind is inert, focus moves in, Escape closes and focus goes back to what opened it.
 * Render it only while it is open. An opener that disappears (a menu item) must hand focus to something that stays, before opening.
 */
export function Dialog({ title, onClose, children, className }: { title: ReactNode; onClose: () => void; children: ReactNode; className?: string }) {
  const ref = useRef<HTMLDialogElement>(null)
  const titleId = useId()
  useLayoutEffect(() => {
    const dialog = ref.current!
    dialog.showModal()
    return () => dialog.close()
  }, [])
  return (
    <dialog ref={ref} aria-labelledby={titleId}
      // A nested dialog's events bubble here in React: only our own count. `close` also arrives when the browser closes it without `cancel`.
      onCancel={e => { if (e.target !== ref.current) return; e.preventDefault(); onClose() }}
      onClose={e => { if (e.target === ref.current && !ref.current.open) onClose() }}
      className={cn('m-auto max-h-[90dvh] w-[min(28rem,calc(100vw-2rem))] overflow-y-auto rounded-xl border border-zinc-200 bg-white p-5 text-zinc-900 backdrop:bg-black/60 dark:border-white/10 dark:bg-hud-1 dark:text-zinc-100', className)}>
      <div className="mb-4 flex items-start justify-between gap-3">
        <h2 id={titleId} className="text-base font-semibold">{title}</h2>
        <button type="button" onClick={onClose} aria-label="Close" className="-m-1 flex size-7 shrink-0 items-center justify-center rounded-md text-muted hover:bg-zinc-100 dark:hover:bg-white/10"><X size={16} /></button>
      </div>
      {children}
    </dialog>
  )
}

/** Cancel and one action. A failed action stays in the dialog with its reason: a toast behind a modal cannot be reached. */
export function ConfirmDialog({ title, confirmLabel, danger = false, onConfirm, onClose, children }: {
  title: string; confirmLabel: string; danger?: boolean; onConfirm: () => unknown; onClose: () => void; children?: ReactNode
}) {
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')
  async function confirm() {
    setBusy(true)
    setError('')
    try {
      await onConfirm()
      onClose()
    } catch (e) {
      setError(errorMessage(e))
      setBusy(false)
    }
  }
  return (
    <Dialog title={title} onClose={onClose}>
      <div className="space-y-3 text-sm">{children}</div>
      {error && <p role="alert" className="mt-3 text-sm text-critical">{error}</p>}
      <div className="mt-5 flex flex-wrap justify-end gap-2">
        <Button onClick={onClose}>Cancel</Button>
        <Button variant={danger ? 'danger' : 'primary'} disabled={busy} onClick={confirm}>{confirmLabel}</Button>
      </div>
    </Dialog>
  )
}
