import { useState } from 'react'
import { LoadView } from '@/components/ui/load-view'
import { useLoad } from '@/hooks/useLoad'
import { useConfirm } from '@/hooks/useConfirm'
import { Button } from '@/components/ui/button'
import { TableWrap } from '@/components/ui/table'
import { apiJson, errorMessage } from '@/lib/api'
import { notify } from '@/lib/notify'
import { useAuth } from '@/store/auth'

interface Archive { name: string; bytes: number; at: number }
interface Listing { dir: string; archives: Archive[]; last_restore: { state?: string; archive?: string; rc?: number }; error?: string }

const field = 'mt-1 block rounded-md border border-zinc-300 bg-white px-2 py-1 text-sm dark:border-white/15 dark:bg-hud-2'

// Encrypted app-state backups of this gateway (scripts/backup.sh, run by the host control agent). The passphrase is typed for each run and is never stored.
export function BackupCard() {
  return useAuth(state => state.role) === 'superadmin' ? <Backups /> : null
}

function Backups() {
  const { load, reload } = useLoad(() => apiJson<Listing>('/api/backups'), { quiet: true })
  const data = load.data
  const [pass, setPass] = useState('')
  const [busy, setBusy] = useState(false)
  const [dialog, ask] = useConfirm()

  // Throws, so the restore question can show why it did not start.
  async function run(path: string, body: Record<string, string>, done: string) {
    if (pass.length < 12) throw new Error('The passphrase must be at least 12 characters')
    setBusy(true)
    try {
      await apiJson(path, { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ passphrase: pass, ...body }) })
      notify.success(done); setPass(''); void reload()
    } finally { setBusy(false) }
  }

  return (
    <section className="relative mb-5 overflow-hidden rounded-md border border-zinc-200 bg-white p-4 dark:border-white/10 dark:bg-hud-1">
      <h3 className="text-sm font-semibold text-zinc-900 dark:text-zinc-100">Backups of this gateway</h3>
      <p className="mt-1 text-xs text-muted">
        One encrypted archive of the settings, certificates and the admin database{data?.dir ? <> in <code>{data.dir}</code></> : ''}. The passphrase is asked for every run and kept nowhere: without it an archive cannot be opened. Copy archives off this machine.
        {data?.error ? ` ${data.error}.` : ''}{data?.last_restore?.state ? ` Last restore: ${data.last_restore.archive} ${data.last_restore.state}${data.last_restore.rc ? ` (exit ${data.last_restore.rc})` : ''}.` : ''}
      </p>
      <div className="mt-3 flex flex-wrap items-end gap-3">
        <label className="text-xs text-muted">Passphrase (12 or more characters)
          <input type="password" autoComplete="off" value={pass} onChange={e => setPass(e.target.value)} className={`${field} w-72 max-w-full`} />
        </label>
        <button type="button" disabled={busy} onClick={() => run('/api/backups', {}, 'Backup made').catch(error => notify.error(errorMessage(error)))} className="rounded-md bg-[#004990] px-4 py-2 text-sm text-white disabled:opacity-50">{busy ? 'Working…' : 'Back up now'}</button>
      </div>
      {dialog}
      <div className="mt-3 empty:hidden"><LoadView load={load} onRetry={reload}>{() => null}</LoadView></div>
      {data && data.archives.length > 0 && (
        <TableWrap label="Backups" className="mt-3">
        <table className="w-full min-w-[34rem] text-left text-xs">
          <thead className="text-muted"><tr><th className="py-1">Archive</th><th>Size</th><th>Made</th><th /></tr></thead>
          <tbody>
            {data.archives.map(a => (
              <tr key={a.name} className="border-t border-zinc-100 dark:border-white/5">
                <td className="py-1 font-mono">{a.name}</td>
                <td>{(a.bytes / 1048576).toFixed(1)} MB</td>
                <td>{new Date(a.at * 1000).toLocaleString()}</td>
                <td className="text-right">
                  <Button size="sm" disabled={busy} onClick={() => ask({
                    title: `Restore ${a.name}?`, label: 'Restore', danger: true,
                    body: <p>This stops the services of this gateway, replaces its settings, certificates and admin database, and the console goes away while it runs.</p>,
                    run: () => run('/api/backups/restore', { name: a.name }, 'Restore started; the console restarts'),
                  })}>Restore</Button>
                </td>
              </tr>
            ))}
          </tbody>
        </table>
        </TableWrap>
      )}
    </section>
  )
}
