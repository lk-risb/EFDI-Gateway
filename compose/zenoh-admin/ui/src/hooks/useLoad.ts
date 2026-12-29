import { useCallback, useEffect, useRef, useState } from 'react'
import { errorMessage } from '@/lib/api'
import { failed, initialLoad, loaded, newlyFailed, type Load } from '@/lib/load'
import { notify } from '@/lib/notify'

/**
 * Loads once, and again every `every` ms. One toast when it starts to fail, none for the polls that fail after it.
 * `key` changes: the old data is dropped and it loads again. `quiet`: the page shows the failure itself and notifies for all its loads at once.
 */
export function useLoad<T>(fetcher: () => Promise<T>, { every, key = '', quiet = false }: { every?: number; key?: string; quiet?: boolean } = {}) {
  const [load, setLoad] = useState<Load<T>>(initialLoad)
  const current = useRef<Load<T>>(load)
  const fetchRef = useRef(fetcher)
  fetchRef.current = fetcher
  const generation = useRef(0)          // an answer to an older question is dropped
  const inFlight = useRef(false)
  const asked = useRef(0)               // order of the questions: an older answer never replaces a newer one
  const answered = useRef(0)

  const set = useCallback((next: Load<T>) => { current.current = next; setLoad(next) }, [])
  const run = useCallback(async () => {
    const mine = generation.current
    const turn = ++asked.current
    const late = () => mine !== generation.current || turn < answered.current
    inFlight.current = true
    try {
      const data = await fetchRef.current()
      if (!late()) { answered.current = turn; set(loaded(data, Date.now())) }
    } catch (e) {
      if (late()) return
      answered.current = turn
      const next = failed(current.current, errorMessage(e))
      if (!quiet && newlyFailed(current.current, next)) notify.error(next.error!)
      set(next)
    } finally {
      if (mine === generation.current) inFlight.current = false
    }
  }, [quiet, set])

  useEffect(() => {
    const answers = generation
    set(initialLoad())
    void run()
    const timer = every ? window.setInterval(() => { if (!inFlight.current) void run() }, every) : undefined
    return () => { answers.current++; inFlight.current = false; window.clearInterval(timer) }
  }, [key, every, run, set])

  return { load, reload: run }
}
