import { useEffect, useState } from 'react'
import { Button } from '@/components/ui/button'
import { Card } from '@/components/ui/card'
import { Field, inputClass } from '@/components/ui/field'
import { LoadView } from '@/components/ui/load-view'
import { useLoad } from '@/hooks/useLoad'
import { apiJson, errorMessage, putLoaded } from '@/lib/api'
import { notify } from '@/lib/notify'

export function ReleaseSignersCard() {
  const { load, reload } = useLoad(() => apiJson<{ count: number; signers: string; loaded_version: string }>('/api/fleet/signers'), { quiet: true })
  const [signers, setSigners] = useState('')
  const [count, setCount] = useState<number | null>(null)
  useEffect(() => { if (load.data) { setCount(load.data.count); setSigners(load.data.signers) } }, [load.data])

  async function save(event: React.FormEvent) {
    event.preventDefault()
    try {
      const out = await putLoaded<{ count: number }>('/api/fleet/signers', { signers }, load.data?.loaded_version)
      setCount(out.count); notify.success(`${out.count} release signer(s) saved; every router gets them at its next pull`)
      await reload()
    } catch (error) { notify.error(errorMessage(error)) }
  }

  return (
    <Card title={`Release signers (${count ?? '…'} key(s))`} description="Gateways and routers accept a release only if one of these keys signed it." className="mb-5">
      <LoadView load={load} onRetry={reload}>{() => null}</LoadView>
      <form onSubmit={save} className="space-y-3">
        <Field label="The line tools/release.sh prints, one per key" more="Every router writes the list itself at its next pull. The gateway follows the declared release in its maintenance window.">
          <textarea value={signers} onChange={e => setSigners(e.target.value)} rows={2} placeholder='you@example namespaces="git" ssh-ed25519 AAAA…' className={`${inputClass} font-mono`} />
        </Field>
        <Button variant="primary" type="submit" disabled={!load.updatedAt}>Save signers</Button>
      </form>
    </Card>
  )
}
