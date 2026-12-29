import { create } from 'zustand'

// Published by Layout.tsx (which safely reads the router's current location
// from inside the router tree) so components rendered outside routing
// entirely can know the current path without touching the router
// instance/context directly.
interface RouteState {
  pathname: string
  setPathname: (p: string) => void
  /** The top bar height and the sidebar width, for the shell panel outside the layout. */
  frame: { topbar: string; collapsed: boolean }
}

export const useRoute = create<RouteState>()((set) => ({
  pathname: '',
  setPathname: (pathname) => set({ pathname }),
  frame: { topbar: '3.5rem', collapsed: false },
}))
