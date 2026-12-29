import { useEffect } from 'react'

/** Escape closes an open menu or drawer and puts focus back on the button that opened it. */
export function useDismiss(open: boolean, close: () => void, trigger?: React.RefObject<HTMLElement | null>) {
  useEffect(() => {
    if (!open) return
    const onKey = (event: KeyboardEvent) => {
      if (event.key !== 'Escape' || event.defaultPrevented) return
      close()
      trigger?.current?.focus()
    }
    window.addEventListener('keydown', onKey)
    return () => window.removeEventListener('keydown', onKey)
  }, [open, close, trigger])
}
