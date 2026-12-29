import { useEffect, useState } from 'react'
import { LoadView } from '@/components/ui/load-view'
import { useLoad } from '@/hooks/useLoad'
import { useConfirm } from '@/hooks/useConfirm'
import { KeyRound, Trash2 } from 'lucide-react'
import { apiJson, errorMessage } from '@/lib/api'
import { notify } from '@/lib/notify'
import { PasswordInput } from '@/components/PasswordInput'

interface Status { configured: boolean; host: string | null; username: string | null; updated_at: string | null }

// The Forgejo read credential routers use when the gateway tells them to update (superadmin). It is kept only on this gateway: a router does not
// store it, it asks for it with its own certificate each time update.sh runs, and only while it is on this gateway's list of routers. The token
// cannot be read back after saving. Use a READ-ONLY token of a machine user (for example efdi-deploy) that can read only the Edge and Inter repositories.
export function DeployCredentialsCard() {
  const { load, reload } = useLoad(() => apiJson<Status>('/api/deploy-credentials'), { quiet: true })
  const status = load.data
  const [host, setHost] = useState('')
  const [username, setUsername] = useState('')
  const [token, setToken] = useState('')
  const [busy, setBusy] = useState(false)
  const [dialog, ask] = useConfirm()

  useEffect(() => {
    if (load.data?.host) setHost(load.data.host)
    if (load.data?.username) setUsername(load.data.username)
  }, [load.data])

  async function save(event: React.FormEvent) {
    event.preventDefault()
    setBusy(true)
    try {
      await apiJson('/api/deploy-credentials', { method: 'PUT', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ host, username, token }) })
      setToken('')
      await reload()
    } catch (error) { notify.error(errorMessage(error)) } finally { setBusy(false) }
  }

  const clear = () => ask({
    title: 'Remove the deploy credentials?', label: 'Remove', danger: true,
    body: <p>Routers will no longer be able to update from the private repository.</p>,
    run: async () => { await apiJson('/api/deploy-credentials', { method: 'DELETE' }); setHost(''); setUsername(''); await reload() },
  })

  const field = 'mt-1 block rounded-md border border-zinc-200 bg-transparent px-3 py-2 font-mono text-sm dark:border-white/10'
  return (
    <section className="mb-5 rounded-lg border border-zinc-200 bg-white p-4 dark:border-white/10 dark:bg-hud-1">
      <h3 className="flex items-center gap-2 text-sm font-semibold text-zinc-900 dark:text-zinc-100"><KeyRound size={15} /> Deploy credentials (Forgejo, read-only)</h3>
      <p className="mt-1 text-xs text-muted">
        Used by routers when they update from the private repository. Kept only on this gateway; a router asks for it with its own certificate and stores nothing.
        A router that is not on this gateway's list of routers gets nothing. The token is never shown again.
        {status?.configured && <> Set: <b>{status.username}</b> at <b>{status.host}</b>{status.updated_at ? `, ${new Date(status.updated_at).toLocaleString()}` : ''}.</>}
        {status && !status.configured && <> <b>Not set</b>: updates from the private repository will fail.</>}
      </p>
      {dialog}
      <div className="mt-3 empty:hidden"><LoadView load={load} onRetry={reload}>{() => null}</LoadView></div>
      <form onSubmit={save} className="mt-3 flex flex-wrap items-end gap-3">
        <label className="text-xs text-muted">Forgejo host
          <input value={host} onChange={e => setHost(e.target.value)} required placeholder="git.example.org" className={`${field} w-56`} autoComplete="off" />
        </label>
        <label className="text-xs text-muted">User
          <input value={username} onChange={e => setUsername(e.target.value)} required placeholder="efdi-deploy" className={`${field} w-40`} autoComplete="off" />
        </label>
        <label className="min-w-56 flex-1 text-xs text-muted">Token (read-only)
          <PasswordInput value={token} onChange={e => setToken(e.target.value)} required autoComplete="new-password" className={`${field} w-full`} />
        </label>
        <button type="submit" aria-label="Save deploy credentials" disabled={!load.updatedAt || busy || !host || !username || token.length < 8} className="rounded-md bg-[#004990] px-4 py-2 text-sm text-white disabled:opacity-40">Save</button>
        {status?.configured && <button type="button" onClick={clear} className="flex items-center gap-1 rounded-md border border-zinc-300 px-3 py-2 text-sm text-critical dark:border-white/10"><Trash2 size={14} /> Remove</button>}
      </form>
    </section>
  )
}
