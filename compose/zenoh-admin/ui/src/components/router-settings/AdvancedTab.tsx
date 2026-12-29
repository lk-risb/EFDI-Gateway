import { useRef, useState } from 'react'
import { UploadCloud } from 'lucide-react'
import { Button } from '@/components/ui/button'
import { Card } from '@/components/ui/card'
import { ConfirmDialog } from '@/components/ui/dialog'
import { Field } from '@/components/ui/field'
import { Toggle } from '@/components/ui/toggle'
import { putRendered } from '@/lib/api'
import { notify } from '@/lib/notify'
import { help } from './help'
import { mono, type TabProps } from './shared'

export function AdvancedTab({ fields, set, canWrite, path, version, onLoaded }: TabProps & { path: string; version: string; onLoaded: () => void }) {
  const input = useRef<HTMLInputElement>(null)
  const [file, setFile] = useState<File | null>(null)

  async function activate(chosen: File) {
    const body = await putRendered(await chosen.text(), version)
    notify.success(body.restarted ? 'Config loaded, activated, and router restarted' : `Config activation status: ${body.status}`)
    onLoaded()
  }

  return (
    <div className="grid items-start gap-4 lg:grid-cols-2">
      <Card title="Router plugins">
        <div className="space-y-4">
          <Toggle label="Enable MQTT listener (zenoh-plugin-mqtt)" disabled={!canWrite} {...help('Enable MQTT listener (zenoh-plugin-mqtt)')}
            checked={fields.mqtt_enabled} onChange={(v) => set('mqtt_enabled', v)} />
          {fields.mqtt_enabled && (
            <Field label="MQTT bind" {...help('MQTT bind')}>
              <input type="text" disabled={!canWrite} className={mono} value={fields.mqtt_bind} onChange={(e) => set('mqtt_bind', e.target.value)} />
            </Field>
          )}
          <Toggle label="Storage plugin loading" disabled={!canWrite} {...help('Storage plugin loading')}
            checked={fields.plugins_loading_enabled} onChange={(v) => set('plugins_loading_enabled', v)} />
        </div>
      </Card>

      <Card title="Configuration file">
        <p className="break-all font-mono text-xs">{path}</p>
        {canWrite && (
          <div className="mt-3">
            <p className="mb-2 text-xs text-muted">Load a saved config.json5. It replaces the running config and restarts the router.</p>
            <input ref={input} type="file" accept=".json5,.json,.conf,.txt" className="hidden" aria-label="Config file"
              onChange={(e) => { setFile(e.target.files?.[0] ?? null); e.target.value = '' }} />
            <Button onClick={() => input.current?.click()}><UploadCloud size={14} /> Load from file</Button>
          </div>
        )}
      </Card>

      {file && (
        <ConfirmDialog title={`Load ${file.name}?`} confirmLabel="Load and restart" danger onClose={() => setFile(null)} onConfirm={() => activate(file)}>
          <p>The file replaces the running router config, and the router restarts. Unsaved changes on this page are lost.</p>
        </ConfirmDialog>
      )}
    </div>
  )
}
