import {create} from 'zustand'
import {apiFetch, apiJson, errorDetail, errorMessage} from '@/lib/api'

export interface BrandingFields {
  org_name: string
  accent_fill: string
  accent_fill_hover: string
  accent_text: string
  accent_ring: string
}

interface BrandingState {
  orgName: string
  accentFill: string
  accentFillHover: string
  accentText: string
  accentRing: string
  logoUrl: string | null
  loaded: boolean                 // true only after the server answered: the form must not save defaults over it
  error: string | null
  fetchBranding: () => Promise<void>
  updateBranding: (fields: Partial<BrandingFields>) => Promise<void>
  uploadLogo: (file: File) => Promise<void>
}

// NATO blue (#004990) as the unbranded default, with lighter hover and ring tints so they stay readable on the dark
// theme. This is what renders before /api/branding resolves, and what it falls back to if that request fails, so it
// must match the backend default (branding.py) or an unbranded/offline load shows a stale colour. TAK ships the same.
const DEFAULTS = {
  orgName: 'EFDI WebUI',
  accentFill: '#004990',
  accentFillHover: '#0a5cb0',
  accentText: '#ffffff',
  accentRing: '#3a86d1',
  logoUrl: null as string | null,
}

function applyAccentVars(accentFill: string, accentFillHover: string, accentText: string, accentRing: string) {
  document.documentElement.style.setProperty('--brand-accent-fill', accentFill)
  document.documentElement.style.setProperty('--brand-accent-fill-hover', accentFillHover)
  document.documentElement.style.setProperty('--brand-accent-text', accentText)
  document.documentElement.style.setProperty('--brand-accent-ring', accentRing)
}

export const useBranding = create<BrandingState>()((set, get) => ({
  ...DEFAULTS,
  loaded: false,
  error: null,
  updateBranding: async (fields) => {
    await apiJson('/api/branding', {
      method: 'PUT',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(fields),
    })
    await get().fetchBranding()
  },
  uploadLogo: async (file) => {
    const form = new FormData()
    form.append('file', file)
    const res = await apiFetch('/api/branding/logo', { method: 'POST', body: form })
    if (!res.ok) throw new Error(errorDetail(await res.json().catch(() => null), res))
    await get().fetchBranding()
  },
  fetchBranding: async () => {
    try {
      const data = await apiJson<{
        org_name: string
        accent_fill: string
        accent_fill_hover: string
        accent_text: string
        accent_ring: string
        logo_url: string | null
      }>('/api/branding')
      applyAccentVars(data.accent_fill, data.accent_fill_hover, data.accent_text, data.accent_ring)
      set({
        orgName: data.org_name,
        accentFill: data.accent_fill,
        accentFillHover: data.accent_fill_hover,
        accentText: data.accent_text,
        accentRing: data.accent_ring,
        logoUrl: data.logo_url,
        loaded: true,
        error: null,
      })
    } catch (e) {
      if (!get().loaded) applyAccentVars(DEFAULTS.accentFill, DEFAULTS.accentFillHover, DEFAULTS.accentText, DEFAULTS.accentRing)
      set({ error: errorMessage(e) })
    }
  },
}))
