import { create } from 'zustand'
import { apiJson } from '@/lib/api'

interface LabelState {
  labels: Record<string, string>
  load: () => Promise<void>
  set: (key: string, label: string) => Promise<void>
}

// Display names we give devices (key = router namespace), shown above the NetBird DNS name.
export const useLabels = create<LabelState>((set) => ({
  labels: {},
  load: async () => {
    try {
      const { labels } = await apiJson<{ labels: Record<string, string> }>('/api/device-labels')
      set({ labels })
    } catch {
      // names are cosmetic: the map falls back to the DNS name
    }
  },
  set: async (key, label) => {
    await apiJson('/api/device-labels', {
      method: 'PUT',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ key, label }),
    })
    set((s) => {
      const labels = { ...s.labels }
      if (label.trim()) labels[key] = label.trim()
      else delete labels[key]
      return { labels }
    })
  },
}))
