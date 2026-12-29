import { create } from 'zustand'

export interface Notification {
  id: string
  type: 'success' | 'error'
  message: string
  timestamp: number
}

interface NotificationState {
  items: Notification[]
  push: (type: Notification['type'], message: string) => void
  clear: () => void
}

const MAX_ITEMS = 20

export const useNotifications = create<NotificationState>((set) => ({
  items: [],
  push: (type, message) =>
    set((s) => ({
      // The same error again moves to the top instead of filling the list, as its toast replaces itself.
      items: [{ id: crypto.randomUUID(), type, message, timestamp: Date.now() }, ...s.items.filter((n) => !(type === 'error' && n.type === type && n.message === message))].slice(0, MAX_ITEMS),
    })),
  clear: () => set({ items: [] }),
}))
