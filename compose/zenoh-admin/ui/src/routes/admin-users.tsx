import { createFileRoute, redirect } from '@tanstack/react-router'
import { useState } from 'react'
import { Button } from '@/components/ui/button'
import { ConfirmDialog, Dialog } from '@/components/ui/dialog'
import { Field, inputClass } from '@/components/ui/field'
import { LoadView } from '@/components/ui/load-view'
import { TableWrap } from '@/components/ui/table'
import { useLoad } from '@/hooks/useLoad'
import { Layout } from '@/components/Layout'
import { PageHeader } from '@/components/PageHeader'
import { PasswordInput } from '@/components/PasswordInput'
import { apiJson, apiFetch, errorDetail, errorMessage } from '@/lib/api'
import { useAuth } from '@/store/auth'
import { notify } from '@/lib/notify'
import { UserPlus, Trash2 } from 'lucide-react'

export const Route = createFileRoute('/admin-users')({
  beforeLoad: () => {
    const { token, role } = useAuth.getState()
    if (!token) throw redirect({ to: '/login' })
    if (role !== 'superadmin') throw redirect({ to: '/' })
  },
  component: AdminUsersPage,
})

interface AdminUser { id: string; username: string; role: string; is_active: boolean; created_at: string }

const ROLE_COLORS: Record<string, string> = {
  superadmin: 'text-purple-800 dark:text-purple-400 bg-purple-400/10',
  admin: 'text-link bg-accent-ring/10',
  readonly: 'text-muted bg-zinc-400/10',
}

function NewAdminModal({ onClose, onCreated }: { onClose: () => void; onCreated: () => void }) {
  const [username, setUsername] = useState('')
  const [password, setPassword] = useState('')
  const [role, setRole] = useState<'admin' | 'superadmin' | 'readonly'>('admin')
  const [loading, setLoading] = useState(false)

  async function handleSubmit(e: React.FormEvent) {
    e.preventDefault()
    setLoading(true)
    try {
      await apiJson('/api/admin-users', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ username, password, role }),
      })
      notify.success(`${username} created`)
      onCreated()
      onClose()
    } catch (e) {
      notify.error(errorMessage(e))
    } finally {
      setLoading(false)
    }
  }

  return (
    <Dialog title="New Admin User" onClose={onClose}>
      <form onSubmit={handleSubmit} className="space-y-3">
        <Field label="Username">
          <input type="text" value={username} onChange={e => setUsername(e.target.value)} required className={inputClass} />
        </Field>
        <PasswordInput label="Password (12 characters or more)" value={password} onChange={e => setPassword(e.target.value)} required className={inputClass} />
        <Field label="Role">
          <select value={role} onChange={e => setRole(e.target.value as 'admin' | 'superadmin' | 'readonly')} className={inputClass}>
            <option value="readonly">readonly</option>
            <option value="admin">admin</option>
            <option value="superadmin">superadmin</option>
          </select>
        </Field>
        <div className="flex gap-2 pt-1">
          <Button className="flex-1" onClick={onClose}>Cancel</Button>
          <Button className="flex-1" variant="primary" type="submit" disabled={loading}>{loading ? 'Creating…' : 'Create'}</Button>
        </div>
      </form>
    </Dialog>
  )
}

function AdminUsersPage() {
  const { load, reload } = useLoad(async () => (await apiJson<{ users: AdminUser[] }>('/api/admin-users')).users)
  const [showNew, setShowNew] = useState(false)
  const [ask, setAsk] = useState<{ kind: 'delete' | 'deactivate'; user: AdminUser } | null>(null)

  async function deleteUser(id: string, username: string) {
    const res = await apiFetch(`/api/admin-users/${id}`, { method: 'DELETE' })
    if (!res.ok) {
      const err = await res.json().catch(() => ({ detail: res.statusText }))
      throw new Error(errorDetail(err, res))
    }
    notify.success(`${username} deleted`)
    void reload()
  }

  async function setActive(id: string, username: string, active: boolean) {
    await apiJson(`/api/admin-users/${id}`, {
      method: 'PATCH',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ is_active: active }),
    })
    notify.success(`${username} ${active ? 'activated' : 'deactivated'}`)
    void reload()
  }

  return (
    <Layout>
      <div className="p-4 sm:p-6">
        <PageHeader count={load.data?.length} countLabel="users" actions={
          <Button variant="primary" onClick={() => setShowNew(true)}>
            <UserPlus size={14} /> New Admin
          </Button>
        } />
        <LoadView load={load} onRetry={reload} isEmpty={u => u.length === 0} empty="No admin users.">
          {users => (
            <TableWrap label="Admin users" className="rounded-md border border-zinc-200 dark:border-white/10">
              <table className="w-full min-w-[34rem] text-sm">
                <thead className="bg-zinc-100 text-muted dark:bg-hud-1">
                  <tr>
                    {['Username', 'Role', 'Status'].map(h => <th key={h} className="px-4 py-3 text-left text-xs font-medium">{h}</th>)}
                    <th className="px-4 py-3 text-right text-xs font-medium">Actions</th>
                  </tr>
                </thead>
                <tbody className="divide-y divide-zinc-200 dark:divide-white/10">
                  {users.map(u => (
                    <tr key={u.id} className="bg-zinc-50 hover:bg-zinc-100 dark:bg-zinc-950 dark:hover:bg-zinc-900/50">
                      <td className="px-4 py-3 font-mono">{u.username}</td>
                      <td className="px-4 py-3">
                        <span className={`rounded-full px-2 py-0.5 text-xs font-medium ${ROLE_COLORS[u.role] ?? 'bg-zinc-400/10 text-muted'}`}>{u.role}</span>
                      </td>
                      <td className={`px-4 py-3 text-xs font-medium ${u.is_active ? 'text-nominal' : 'text-muted'}`}>{u.is_active ? 'active' : 'inactive'}</td>
                      <td className="px-4 py-3">
                        <div className="flex justify-end gap-2">
                          <Button size="sm" onClick={() => u.is_active ? setAsk({ kind: 'deactivate', user: u })
                            : void setActive(u.id, u.username, true).catch(e => notify.error(errorMessage(e)))}>
                            {u.is_active ? 'Deactivate' : 'Activate'}
                          </Button>
                          <Button size="sm" variant="danger" onClick={() => setAsk({ kind: 'delete', user: u })}><Trash2 size={14} /> Delete</Button>
                        </div>
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </TableWrap>
          )}
        </LoadView>
      </div>
      {showNew && <NewAdminModal onClose={() => setShowNew(false)} onCreated={reload} />}
      {ask?.kind === 'delete' && (
        <ConfirmDialog title={`Delete ${ask.user.username}?`} confirmLabel="Delete" danger onClose={() => setAsk(null)}
          onConfirm={() => deleteUser(ask.user.id, ask.user.username)}>
          <p>This cannot be undone.</p>
        </ConfirmDialog>
      )}
      {ask?.kind === 'deactivate' && (
        <ConfirmDialog title={`Deactivate ${ask.user.username}?`} confirmLabel="Deactivate" danger onClose={() => setAsk(null)}
          onConfirm={() => setActive(ask.user.id, ask.user.username, false)}>
          <p>This account can no longer sign in until you activate it again.</p>
        </ConfirmDialog>
      )}
    </Layout>
  )
}
