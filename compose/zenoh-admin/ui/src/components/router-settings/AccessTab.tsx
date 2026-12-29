import { Card } from '@/components/ui/card'
import { Field } from '@/components/ui/field'
import { help, HELP } from './help'
import { LineList, type TabProps } from './shared'

export type Agreement = { digest: string; ca_fingerprints: string[] }

const BOXES = [
  { title: 'Edge routers', rows: [['Edge routers', 'edge_routers']] },
  { title: 'Partners', rows: [['Partners (read-only)', 'partners'], ['Shared keys (to a partner)', 'share_keys']] },
  { title: 'Upstream and other gateways', rows: [['Trusted peers (strict mode)', 'trusted_peers'], ['Upstream limits', 'upstream_limits'], ['Gateway peers', 'gateway_peers']] },
] as const satisfies readonly { title: string; rows: readonly (readonly [keyof typeof HELP, string])[] }[]

export function AccessTab({ fields, set, canWrite, agreement }: TabProps & { agreement: Agreement | null }) {
  return (
    <div className="space-y-4">
      {fields.edge_routers.length > 0 && fields.trusted_peers.length === 0 && (
        <p className="rounded-md border border-critical-border bg-critical-surface px-3 py-2 text-sm text-critical">
          Trusted peers is empty, so any valid certificate has full access to this gateway&apos;s data. Add the upstream routers it dials to Trusted peers.
        </p>
      )}
      <div className="grid items-start gap-4 lg:grid-cols-2">
        {BOXES.map((box) => (
          <Card key={box.title} title={box.title}>
            <div className="space-y-4">
              {box.rows.map(([label, key]) => (
                <Field key={key} label={label} {...help(label)}>
                  <LineList rows={3} disabled={!canWrite} value={fields[key]} onChange={(v) => set(key, v)} />
                </Field>
              ))}
              {box.title === 'Partners' && agreement && fields.partners.length > 0 && (
                <div className="rounded-md border border-zinc-200 px-3 py-2 text-xs dark:border-white/10">
                  <p className="font-medium">Read these aloud to each partner and have them read the same back</p>
                  <p className="mt-1">Agreement digest (saved config)</p>
                  <p className="break-words font-mono">{agreement.digest}</p>
                  {agreement.ca_fingerprints.map((fp) => <p key={fp} className="mt-1">CA fingerprint<br /><span className="break-words font-mono">{fp}</span></p>)}
                </div>
              )}
            </div>
          </Card>
        ))}
      </div>
    </div>
  )
}
