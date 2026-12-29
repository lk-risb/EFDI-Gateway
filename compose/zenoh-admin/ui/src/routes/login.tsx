import { createFileRoute, useNavigate } from '@tanstack/react-router'
import { useEffect, useState } from 'react'
import { useAuth } from '@/store/auth'
import { errorDetail, errorMessage } from '@/lib/api'
import { useBranding } from '@/store/branding'
import { codeMessage, ENDED_KEY } from '@/lib/signin'
import { PasswordInput } from '@/components/PasswordInput'

export const Route = createFileRoute('/login')({
  component: LoginPage,
})

function LoginPage() {
  const [username, setUsername] = useState('')
  const [password, setPassword] = useState('')
  const [loading, setLoading] = useState(false)
  const { setToken } = useAuth()
  const navigate = useNavigate()
  const orgName = useBranding((s) => s.orgName)
  const logoUrl = useBranding((s) => s.logoUrl)
  const [oidc, setOidc] = useState<{ enabled: boolean; provider_name: string } | null>(null)
  const [message, setMessage] = useState(() => sessionStorage.getItem(ENDED_KEY) ?? codeMessage(new URLSearchParams(window.location.search).get('error')))
  useEffect(() => { sessionStorage.removeItem(ENDED_KEY) }, [])   // said once

  useEffect(() => {
    fetch('/auth/oidc/config', { credentials: 'include' })
      .then((r) => (r.ok ? r.json() : null))
      .then(setOidc)
      .catch(() => {})
  }, [])

  async function handleSubmit(e: React.FormEvent) {
    e.preventDefault()
    setLoading(true)
    setMessage('')
    try {
      const res = await fetch('/auth/login', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        credentials: 'include',
        body: JSON.stringify({ username, password }),
      })
      if (res.status === 429) throw new Error('Too many requests from this address. Wait a minute, then try again.')
      if (!res.ok) throw new Error(errorDetail(await res.json().catch(() => null), res))
      const { access_token } = await res.json()
      const payload = JSON.parse(atob(access_token.split('.')[1]))
      setToken(access_token, payload.role, payload.username, payload.auth_provider)
      navigate({ to: '/' })
    } catch (err) {
      setMessage(errorMessage(err))
    } finally {
      setLoading(false)
    }
  }

  return (
    <div className="min-h-screen flex items-center justify-center bg-zinc-50 dark:bg-hud-0 hud-grid-bg">
      <div className="hud-glass w-full max-w-sm space-y-6 p-8 border border-zinc-200 dark:border-white/10">
        <div className="flex flex-col items-center text-center">
          {logoUrl && <img src={logoUrl} alt="" className="w-20 h-20 rounded-md object-contain mb-4" />}
          <h1 className="font-display text-3xl font-bold tracking-tight text-zinc-900 dark:text-white">{orgName}</h1>
          <p className="hud-label text-xs text-muted mt-2">Sign in to manage the Zenoh router</p>
        </div>
        <form onSubmit={handleSubmit} className="space-y-4">
          <div className="space-y-1">
            <label htmlFor="username" className="hud-label text-xs text-muted">Username</label>
            <input
              id="username"
              autoComplete="username"
              type="text"
              value={username}
              onChange={e => setUsername(e.target.value)}
              required
              className="w-full px-3 py-2 rounded-md bg-zinc-200 dark:bg-hud-2 border border-zinc-300 dark:border-white/10 text-zinc-900 dark:text-white text-sm focus:outline-none focus:ring-2 focus:ring-accent-ring"
            />
          </div>
          <div className="space-y-1">
            <label htmlFor="password" className="hud-label text-xs text-muted">Password</label>
            <PasswordInput
              id="password"
              autoComplete="current-password"
              value={password}
              onChange={e => setPassword(e.target.value)}
              required
              className="w-full px-3 py-2 rounded-md bg-zinc-200 dark:bg-hud-2 border border-zinc-300 dark:border-white/10 text-zinc-900 dark:text-white text-sm focus:outline-none focus:ring-2 focus:ring-accent-ring"
            />
          </div>
          <button
            type="submit"
            disabled={loading}
            className="w-full py-2.5 rounded-md bg-accent-fill hover:bg-accent-fill-hover text-accent-text text-sm font-semibold uppercase tracking-wider disabled:opacity-50 transition-colors"
          >
            {loading ? 'Signing in…' : 'Sign in'}
          </button>
          {message && <p role="alert" className="text-sm text-critical">{message}</p>}
        </form>
        {oidc?.enabled && (
          <>
            <div className="flex items-center gap-3">
              <div className="flex-1 h-px bg-zinc-200 dark:bg-white/10" />
              <span className="hud-label text-[10px] text-muted">or</span>
              <div className="flex-1 h-px bg-zinc-200 dark:bg-white/10" />
            </div>
            <a
              href="/auth/oidc/login"
              className="block w-full py-2.5 rounded-md border border-zinc-300 dark:border-white/10 bg-zinc-100 dark:bg-hud-2 hover:bg-zinc-200 dark:hover:bg-zinc-700 text-zinc-900 dark:text-white text-sm font-semibold text-center transition-colors"
            >
              Sign in with {oidc.provider_name}
            </a>
          </>
        )}
      </div>
    </div>
  )
}
