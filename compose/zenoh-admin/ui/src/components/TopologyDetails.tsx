import {useEffect, useState} from 'react'
import {X} from 'lucide-react'
import {useAuth} from '@/store/auth'
import {useLabels} from '@/store/labels'
import {errorMessage} from '@/lib/api'
import {notify} from '@/lib/notify'
import {StatusPill} from '@/components/StatusPill'
import {DownstreamCard} from '@/components/DownstreamCard'
import {FlowLinkCard} from '@/components/FlowLinkCard'
import {layerOf, nodeLabel, secondaryName, subtitle, TITLES} from '@/components/TopologyMap'
import type {TopologyNode, TopologyTransportEdge} from '@/lib/topology'

interface Rule { kind: 'Dials' | 'Accepts' | 'Denied'; text: string }

// Design rules by layer (docs 12 and 15). They describe what each layer is built to allow; the live Zenoh ACL is
// generated on the Router settings page and the NetBird policies live in the NetBird dashboard.
function rulesFor(node: TopologyNode): Rule[] {
  switch (node.c2?.kind ?? layerOf(node)) {
    case 'tak':
      return [{ kind: 'Accepts', text: 'The gateway pushes to TAK Server on 8089/tcp (mutual TLS); the tak-bridge pulls from it.' }]
    case 'sitaware':
      return [
        { kind: 'Accepts', text: 'SitaWare HQ polls the NVG feed the gateway serves on 8088/tcp.' },
        { kind: 'Dials', text: 'The gateway sends NFFI/FFI to SitaWare on the configured NFFI port.' },
      ]
    case 'edge':
      return [
        { kind: 'Dials', text: 'The gateway or an intermediate router on 7447/tcp (7449/udp with QUIC). The edge opens the connection.' },
        { kind: 'Accepts', text: 'Only signed status and restart commands, on its own <root>/ctl/cmd key.' },
        { kind: 'Denied', text: 'No protocol data comes down to it: the router ACL denies subscribing to or querying the pod data.' },
      ]
    case 'gateway':
      return [
        { kind: 'Dials', text: 'The upstream routers on 7447/tcp and 7448/tcp.' },
        { kind: 'Accepts', text: 'Edge routers on 7447/tcp (7449/udp with QUIC); the admin console on 1414/tcp from the admin group.' },
        { kind: 'Denied', text: 'With Trusted peers filled in (strict mode), a certificate that is not listed gets no data.' },
      ]
    case 'upstream':
      return [{ kind: 'Accepts', text: 'Connections from the gateway on 7447/tcp and 7448/tcp; the certificate name is checked on both sides.' }]
    default:
      return []
  }
}

const ruleTone: Record<Rule['kind'], string> = {
  Dials: 'bg-accent-fill/15 text-link',
  Accepts: 'bg-green-500/15 text-nominal',
  Denied: 'bg-red-500/15 text-critical',
}

function Section({ title, children }: { title: string; children: React.ReactNode }) {
  return (
    <section className="border-t border-zinc-200 px-5 py-4 dark:border-white/10">
      <h3 className="mb-3 text-xs font-medium uppercase tracking-wide text-muted">{title}</h3>
      {children}
    </section>
  )
}

/** Side panel of the topology view: what the selected router is, what it is connected to, its traffic and its access rules. */
export function TopologyDetails({
  node,
  nodes,
  transportEdges,
  onSelect,
  onClose,
}: {
  node: TopologyNode
  nodes: TopologyNode[]
  transportEdges: TopologyTransportEdge[]
  onSelect: (namespace: string) => void
  onClose: () => void
}) {
  const labels = useLabels((s) => s.labels)
  const setLabel = useLabels((s) => s.set)
  const role = useAuth((s) => s.role)
  const canRename = role === 'admin' || role === 'superadmin'
  const [draft, setDraft] = useState(labels[node.namespace] ?? '')
  useEffect(() => setDraft(labels[node.namespace] ?? ''), [node.namespace, labels])
  const saveLabel = async (value: string) => {
    try {
      await setLabel(node.namespace, value)
      notify.success(value.trim() ? 'Name saved' : 'Name cleared')
    } catch (e) { notify.error(errorMessage(e)) }
  }
  const byNamespace = new Map(nodes.map((n) => [n.namespace, n]))
  const parent = node.parent_namespace ? byNamespace.get(node.parent_namespace) : undefined
  const children = nodes.filter((n) => n.parent_namespace === node.namespace)
  const links = transportEdges.flatMap((edge) => {
    const other = edge.source === node.namespace ? edge.target : edge.target === node.namespace ? edge.source : null
    const peer = other ? byNamespace.get(other) : undefined
    return peer ? [{ peer, edge, direction: edge.source === node.namespace ? 'out' : 'in' }] : []
  })
  const rules = rulesFor(node)

  const connection = (n: TopologyNode, label: string, extra?: string) => (
    <li key={`${label}${n.namespace}`}>
      <button onClick={() => onSelect(n.namespace)} className="flex w-full items-center gap-3 rounded-md px-2 py-1.5 text-left hover:bg-zinc-100 dark:hover:bg-white/[0.05]">
        <span className={`size-2 shrink-0 rounded-full ${n.online ? (n.healthy ? 'bg-green-500' : 'bg-amber-500') : 'bg-red-500'}`} />
        <span className="min-w-0 flex-1">
          <span className="block truncate text-sm font-medium text-zinc-800 dark:text-zinc-100">{nodeLabel(n, labels)}</span>
          <span className="block truncate font-mono text-[11px] text-muted">{secondaryName(n, labels) ?? n.namespace}</span>
          <span className="block text-[11px] text-muted">{label}{extra ? ` · ${extra}` : ''}</span>
        </span>
      </button>
    </li>
  )

  return (
    <aside className="flex h-full w-full flex-col overflow-y-auto border-l border-zinc-200 bg-white dark:border-white/10 dark:bg-hud-1">
      <div className="flex items-start justify-between gap-3 px-5 py-4">
        <div className="min-w-0">
          <p className="text-xs text-muted">{TITLES[layerOf(node)]}</p>
          <h2 className="mt-0.5 break-words text-xl font-semibold text-zinc-900 dark:text-white">{nodeLabel(node, labels)}</h2>
          {secondaryName(node, labels) && <p className="mt-0.5 break-all font-mono text-xs text-muted">{secondaryName(node, labels)}</p>}
          <div className="mt-2 flex flex-wrap gap-2">
            <StatusPill text={node.pending ? 'pending' : node.online ? (node.healthy ? 'healthy' : 'degraded') : 'offline'} tone={!node.pending && node.online && node.healthy ? 'ok' : node.pending ? 'neutral' : 'warn'} />
            {node.pending && <span className="text-xs text-muted">{subtitle(node)}{node.pending_note ? ` — ${node.pending_note}` : ''}. Nothing has reached this gateway from it yet.</span>}
            {!node.c2 && node.reported !== false && <StatusPill text={node.verified ? 'identity verified' : 'unverified'} tone={node.verified ? 'ok' : 'warn'} />}
          </div>
        </div>
        <button onClick={onClose} aria-label="Close details" className="flex size-7 shrink-0 items-center justify-center rounded-md text-muted hover:bg-zinc-100 hover:text-zinc-900 dark:hover:bg-white/[0.05] dark:hover:text-white">
          <X size={16} />
        </button>
      </div>

      {canRename && (
        <Section title="Display name">
          <form className="flex gap-2" onSubmit={(e) => { e.preventDefault(); void saveLabel(draft) }}>
            <input
              aria-label="Display name"
              value={draft}
              onChange={(e) => setDraft(e.target.value)}
              maxLength={48}
              placeholder={nodeLabel(node)}
              className="min-w-0 flex-1 rounded-md border border-zinc-300 bg-transparent px-2.5 py-1.5 text-sm dark:border-white/15"
            />
            <button type="submit" className="rounded-md bg-accent-fill px-3 py-1.5 text-sm text-accent-text hover:bg-accent-fill-hover">Save</button>
            {labels[node.namespace] && (
              <button type="button" onClick={() => void saveLabel('')} className="rounded-md px-2 py-1.5 text-sm text-muted hover:bg-zinc-100 dark:hover:bg-white/[0.05]">Reset</button>
            )}
          </form>
        </Section>
      )}

      <Section title="Overview">
        <dl className="grid grid-cols-[6.5rem_minmax(0,1fr)] gap-x-3 gap-y-2 text-sm">
          <dt className="text-muted">Namespace</dt><dd className="break-all font-mono text-xs text-zinc-800 dark:text-zinc-200">{node.namespace}</dd>
          {!node.c2 && <><dt className="text-muted">Role</dt><dd className="text-zinc-800 dark:text-zinc-200">{node.role}</dd></>}
          {!node.c2 && <><dt className="text-muted">Config result</dt><dd className="text-zinc-800 dark:text-zinc-200">{node.config_status ? `${node.config_status} · v${node.config_status_version}` : 'No result reported'}</dd></>}
          {node.host && <><dt className="text-muted">NetBird name</dt><dd className="break-all text-zinc-800 dark:text-zinc-200">{node.host}{node.host_port ? `:${node.host_port}` : ''}</dd></>}
          {node.router_zid && <><dt className="text-muted">Zenoh ID</dt><dd className="break-all font-mono text-xs text-zinc-800 dark:text-zinc-200">{node.router_zid}</dd></>}
          <dt className="text-muted">Last seen</dt><dd className="text-zinc-800 dark:text-zinc-200">{node.last_seen_seconds < 60 ? `${Math.round(node.last_seen_seconds)} s ago` : `${Math.round(node.last_seen_seconds / 60)} min ago`}</dd>
        </dl>
      </Section>

      <Section title="Connections">
        {!parent && children.length === 0 && links.length === 0 ? (
          <p className="text-sm text-muted">No links reported.</p>
        ) : (
          <ul className="-mx-2 space-y-0.5">
            {parent && connection(parent, 'Parent')}
            {children.map((c) => connection(c, 'Downstream'))}
            {links.map(({ peer, edge, direction }) => connection(peer, direction === 'out' ? 'Dials' : 'Dialled by', edge.protocols.join(', ') || 'transport'))}
          </ul>
        )}
      </Section>

      <Section title="Traffic">
        <FlowLinkCard node={node} />
        <DownstreamCard node={node} nodes={nodes} />
      </Section>

      {rules.length > 0 && (
        <Section title="Access rules">
          <ul className="space-y-2.5">
            {rules.map((r) => (
              <li key={r.text} className="flex items-start gap-3 text-sm text-zinc-700 dark:text-zinc-300">
                <span className={`mt-0.5 shrink-0 rounded-md px-2 py-0.5 text-[11px] font-medium ${ruleTone[r.kind]}`}>{r.kind}</span>
                <span>{r.text}</span>
              </li>
            ))}
          </ul>
          <p className="mt-3 text-[11px] text-muted">Rules by layer, as designed. The live router ACL is on the Router settings page; NetBird policies are managed in the NetBird dashboard.</p>
        </Section>
      )}
    </aside>
  )
}
