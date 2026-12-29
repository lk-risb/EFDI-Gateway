import { useEffect, useRef, useState } from 'react'
import { Plus, RefreshCw, Save, Upload } from 'lucide-react'
import { Button } from '@/components/ui/button'
import { Card } from '@/components/ui/card'
import { ConfirmDialog } from '@/components/ui/dialog'
import { Field, inputClass } from '@/components/ui/field'
import { LoadView } from '@/components/ui/load-view'
import { useLoad } from '@/hooks/useLoad'
import { apiJson, putRendered } from '@/lib/api'
import { notify } from '@/lib/notify'
import { fetchTopology } from '@/lib/topology'

const SAFE_ENDPOINT_RE = /^[A-Za-z0-9._/:-]+$/

function replaceConnectEndpoint(rendered: string, endpoint: string): string | null {
  const match = rendered.match(/(connect:\s*\{[\s\S]*?endpoints:\s*\[)([\s\S]*?)(\]\s*,)/m)
  if (!match) return null
  const [full, prefix, body, suffix] = match
  const parts = body.split(',').map((item) => item.trim()).filter(Boolean).filter((item) => item.replace(/^"|"$/g, '') !== endpoint)
  parts.push(JSON.stringify(endpoint))
  return rendered.replace(full, `${prefix}${parts.join(', ')}${suffix}`)
}

/**
 * The router's config.json5 as text. It and the form above write the same file, so only one of them may hold unsaved changes,
 * and `revision` makes it read the file again after anything else wrote it.
 */
export function RawConfigCard({ localName, path, formDirty, revision, onDirty, onSaved }: {
  localName: string; path: string; formDirty: boolean; revision: number; onDirty: (dirty: boolean) => void; onSaved: () => void
}) {
  const [router, setRouter] = useState('local')
  // Null while the text is as read: a copy made after the read would look like an edit for one render.
  const [edit, setText] = useState<string | null>(null)
  const [endpoint, setEndpoint] = useState('')
  const [fileError, setFileError] = useState('')
  const [asking, setAsking] = useState(false)
  const file = useRef<HTMLInputElement>(null)

  const targets = useLoad(async () => (await fetchTopology()).nodes.filter((n) => n.config_fields && n.namespace !== localName), { key: localName })
  const config = useLoad(async () => {
    if (router === 'local') return apiJson<{ rendered: string; loaded_version?: string }>('/api/config/rendered')
    const target = targets.load.data?.find((n) => n.namespace === router)
    if (!target?.config_fields) throw new Error('No config snapshot is available for the selected router')
    return apiJson<{ rendered: string; loaded_version?: string }>('/api/config/render', {
      method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(target.config_fields),
    })
  }, { key: `${router}:${revision}` })

  const rendered = config.load.data?.rendered
  useEffect(() => { setText(null); setFileError('') }, [rendered, config.load.updatedAt])
  const text = edit ?? rendered ?? ''
  const local = router === 'local'
  // A text that did not load must never be saved over the router's config.
  const ready = config.load.updatedAt !== null && config.load.error === null
  const dirty = local && ready && text !== rendered
  useEffect(() => onDirty(dirty), [dirty, onDirty])

  function open(chosen: File | undefined) {
    if (!chosen) return
    chosen.text().then((t) => { setText(t); setFileError('') }, () => setFileError('Could not read the selected file'))
  }
  function addEndpoint() {
    const value = endpoint.trim()
    if (!value) return notify.error('Enter a router endpoint first')
    if (!SAFE_ENDPOINT_RE.test(value)) return notify.error('Router endpoint contains unsupported characters')
    const next = replaceConnectEndpoint(text, value)
    if (!next) return notify.error('Could not locate connect.endpoints in the current config')
    setText(next)
    notify.success('Endpoint added to connect.endpoints')
  }
  async function save() {
    const body = await putRendered(text, config.load.data?.loaded_version)
    notify.success(body.restarted ? 'Router saved, activated, and restarted' : `Config activation status: ${body.status}`)
    onSaved()
  }

  return (
    <Card title="Raw router config" description="config.json5 as text, for what the form does not cover.">
      <div className="space-y-3">
        <div className="grid gap-3 md:grid-cols-2">
          <Field label="Router">
            <select className={inputClass} value={router} disabled={dirty} onChange={(e) => setRouter(e.target.value)}>
              <option value="local">local · this host</option>
              {targets.load.data?.map((n) => <option key={n.namespace} value={n.namespace}>{n.namespace}</option>)}
            </select>
          </Field>
          <div className="flex flex-wrap items-end gap-2">
            <Field label="Endpoint to add" className="min-w-[12rem] flex-1">
              <input className={`${inputClass} font-mono`} disabled={!local || formDirty} value={endpoint} placeholder="tls/router-b.example.org:7447" onChange={(e) => setEndpoint(e.target.value)} />
            </Field>
            <Button disabled={!local || !ready || formDirty} onClick={addEndpoint}><Plus size={14} /> Add to connect.endpoints</Button>
          </div>
        </div>

        <div className="empty:hidden"><LoadView load={targets.load} onRetry={() => void targets.reload()}>{() => null}</LoadView></div>
        <div className="empty:hidden"><LoadView load={config.load} onRetry={() => void config.reload()}>{() => null}</LoadView></div>
        {fileError && <p className="text-sm text-critical">{fileError}</p>}

        <textarea aria-label="Router config text" spellCheck={false} readOnly={!local || formDirty} value={text} onChange={(e) => setText(e.target.value)}
          className={`${inputClass} min-h-[24rem] font-mono text-xs leading-5`} />

        <div className="flex flex-wrap items-center gap-2">
          <Button variant="primary" disabled={!local || !ready || formDirty} onClick={() => setAsking(true)}><Save size={14} /> Save this text</Button>
          <input ref={file} type="file" accept=".json5,.json,.txt" className="hidden" aria-label="File to edit" onChange={(e) => { open(e.target.files?.[0]); e.target.value = '' }} />
          <Button disabled={!local || !ready || formDirty} onClick={() => file.current?.click()}><Upload size={14} /> Open a file in the editor</Button>
          <Button onClick={() => void config.reload()}><RefreshCw size={14} /> Read from disk</Button>
        </div>
        <p className="break-all text-xs text-muted">
          {!local ? 'The snapshot of another router is read-only here.' : formDirty ? 'Save or reload the form first: it has unsaved changes.' : `File: ${path}`}
        </p>
      </div>

      {asking && (
        <ConfirmDialog title="Save this text and restart the router?" confirmLabel="Save and restart" onClose={() => setAsking(false)} onConfirm={save}>
          <p>The text replaces the running router config. Every link to the router drops for a short time.</p>
        </ConfirmDialog>
      )}
    </Card>
  )
}
