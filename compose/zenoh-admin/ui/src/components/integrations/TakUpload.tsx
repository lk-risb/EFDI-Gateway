import { useState } from 'react'
import { UploadCloud } from 'lucide-react'
import { apiFetch, errorDetail, errorMessage } from '@/lib/api'
import { notify } from '@/lib/notify'
import { Button } from '@/components/ui/button'

const INPUT = 'mt-1 block w-full text-xs text-muted file:mr-3 file:rounded-md file:border-0 file:bg-zinc-200 file:px-3 file:py-1.5 file:text-xs file:text-zinc-900 disabled:opacity-50 dark:file:bg-white/10 dark:file:text-white'

type Part = 'ca_root' | 'certificate' | 'private_key' | 'service_package'

/** Held by the page, not the form: the chosen files stay when their group is closed. */
export function useTakUpload(onUploaded: () => Promise<unknown>) {
  const [files, setFiles] = useState<Partial<Record<Part, File>>>({})
  const [uploading, setUploading] = useState(false)
  // A new round makes new file inputs: an emptied choice must not stay written in them.
  const [round, setRound] = useState(0)
  const chosen = Object.entries(files)

  const pick = (part: Part, file: File | undefined) => setFiles(f => {
    const next = { ...f, [part]: file }
    if (!file) delete next[part]
    return next
  })
  const clear = () => { setFiles({}); setRound(r => r + 1) }

  async function upload() {
    setUploading(true)
    try {
      const form = new FormData()
      for (const [part, file] of chosen) form.append(part, file)
      const response = await apiFetch('/api/integrations/tak', { method: 'POST', body: form })
      const body = await response.json().catch(() => ({ detail: response.statusText }))
      if (!response.ok) throw new Error(errorDetail(body, response))
      notify.success('TAK client credentials uploaded. Restart the TAK bridge to apply them.')
      clear()
      await onUploaded()
    } catch (e) {
      notify.error(errorMessage(e))
    } finally {
      setUploading(false)
    }
  }

  return { files, round, uploading, pick, clear, upload }
}

export function TakUpload({ canWrite, state }: { canWrite: boolean; state: ReturnType<typeof useTakUpload> }) {
  const { files, round, uploading, pick, clear, upload } = state
  const any = Object.keys(files).length > 0
  const input = (part: Part, accept: string, extra = '') => <>
    <input key={round} type="file" disabled={!canWrite} accept={accept} onChange={e => pick(part, e.target.files?.[0])} className={`${INPUT} ${extra}`} />
    {files[part] && <span className="mt-1 block break-all">Chosen: {files[part]?.name}</span>}
  </>

  return (
    <div className="mt-3 rounded-md border border-zinc-200 p-3 dark:border-white/10">
      <p className="mb-2 text-[11px] text-muted">
        TAK Server client credentials (mTLS), generated via <code>make add-service NAME=efdi-pod</code>
        in the TAK repo (writes <code>certs/efdi-pod/{'{ca,cert,key}'}.pem</code>). Two ways to upload —
        pick either one, not both.
      </p>
      <p className="mb-1.5 text-[10.5px] font-medium text-muted">Option A — one file at a time</p>
      <div className="grid gap-3 sm:grid-cols-3">
        <label className="text-xs text-muted">
          CA root
          {input('ca_root', '.pem,.crt,.cer')}
        </label>
        <label className="text-xs text-muted">
          Certificate
          {input('certificate', '.pem,.crt,.cer')}
        </label>
        <label className="text-xs text-muted">
          Private key
          {input('private_key', '.pem,.key')}
        </label>
      </div>
      <p className="mb-1.5 mt-3 text-[10.5px] font-medium text-muted">
        Option B — zip the whole <code>certs/efdi-pod/</code> folder and upload it as one file
      </p>
      <label className="text-xs text-muted">
        Service package (.zip)
        {input('service_package', '.zip', 'max-w-xs')}
      </label>
      <div className="mt-3 flex flex-wrap items-center gap-2">
        <button
          disabled={!canWrite || uploading || !any}
          onClick={() => void upload()}
          className="flex items-center gap-2 rounded-md border border-accent-ring/50 px-3 py-1.5 text-xs text-link disabled:opacity-40"
        >
          <UploadCloud size={13} /> {uploading ? 'Uploading…' : 'Upload TAK package'}
        </button>
        {any && <Button variant="link" size="sm" disabled={uploading} onClick={clear}>Clear chosen files</Button>}
      </div>
    </div>
  )
}
