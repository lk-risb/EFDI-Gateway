import { create } from 'zustand'

export type Mode = 'efdi' | 'cluster'

const KEY = 'efdi-mode'

function read(): Mode {
  try { return localStorage.getItem(KEY) === 'cluster' ? 'cluster' : 'efdi' } catch { return 'efdi' }
}

// Which console the sidebar shows: the EFDI one or the Kubernetes cluster one. Remembered in the browser only.
export const useMode = create<{ mode: Mode; setMode: (m: Mode) => void }>((set) => ({
  mode: read(),
  setMode: (mode) => {
    try { localStorage.setItem(KEY, mode) } catch { /* private window */ }
    set({ mode })
  },
}))
