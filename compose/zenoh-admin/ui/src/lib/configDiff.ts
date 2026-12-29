// What a Save is about to change, in words. The server's widening/narrowing summary covers access only: a changed port is not in it.
const LABELS: Record<string, string> = {
  mtls_port: 'Local mTLS port', local_tcp_port: 'Local TCP port', fabric_endpoints: 'Fabric endpoints', swarm_endpoints: 'Swarm routers',
  fabric_tls_profile: 'Fabric mTLS identity', verify_name_on_connect: 'Verify name on connect', plugins_loading_enabled: 'Storage plugin loading',
  enable_quic: 'QUIC listener', quic_port: 'QUIC port', mqtt_enabled: 'MQTT listener', mqtt_bind: 'MQTT bind', link_lease_ms: 'Link lease (ms)',
  link_keep_alive: 'Keep-alives per lease', edge_routers: 'Edge routers', trusted_peers: 'Trusted peers', gateway_peers: 'Gateway peers',
  partners: 'Partners', upstream_limits: 'Upstream limits', share_keys: 'Shared keys', publish_prefix: 'Data publish prefix',
  namespace_prefix: 'Org namespace prefix', partner_namespace: 'Partner namespace', inbound_namespace: 'Inbound namespace',
}

const show = (v: unknown) => (typeof v === 'boolean' ? (v ? 'on' : 'off') : v === '' ? 'empty' : String(v))

export function changedFields(before: object, after: object): string[] {
  const out: string[] = []
  for (const [key, now] of Object.entries(after)) {
    const was = (before as Record<string, unknown>)[key]
    if (key === 'fabric_endpoint' || JSON.stringify(was) === JSON.stringify(now)) continue   // the first endpoint again
    const label = LABELS[key] ?? key
    if (Array.isArray(now)) {
      const old = (was ?? []) as string[]
      const added = now.filter(x => !old.includes(x)), removed = old.filter(x => !now.includes(x))
      const parts = [added.length ? `added ${added.join(', ')}` : '', removed.length ? `removed ${removed.join(', ')}` : ''].filter(Boolean)
      out.push(`${label}: ${parts.join('; ') || 'order changed'}`)
    } else out.push(`${label}: ${show(was)} to ${show(now)}`)
  }
  return out
}

/** The lists as the server leaves them after "Cut now" (api/access_tools.py), so a later Save does not put the name back. */
export function withoutName<T extends object>(fields: T, kind: string, name: string): T {
  const wanted = name.trim().toLowerCase()
  const { partners, edge_routers } = fields as { partners?: string[]; edge_routers?: string[] }
  if (kind === 'partner') return { ...fields, partners: partners?.filter(p => p.split(':')[0].trim().toLowerCase() !== wanted) }
  return { ...fields, edge_routers: edge_routers?.filter(r => r.trim().toLowerCase() !== wanted && r.trim().split('/').pop()!.toLowerCase() !== wanted) }
}
