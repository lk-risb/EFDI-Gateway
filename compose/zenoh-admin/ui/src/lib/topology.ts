import { apiJson } from '@/lib/api'

export interface TopologyNode {
  namespace: string
  router_zid: string | null
  parent_namespace: string | null
  role: 'hq' | 'pod' | 'peer' | 'c2'
  hostname?: string | null       // C2 only: the NetBird name of the machine, when known
  children: string[]
  healthy: boolean
  online: boolean
  last_seen_seconds: number
  reported?: boolean
  pending?: 'listed' | 'issued' | 'in_transit' | 'delivered'   // edge router the gateway expects but has not heard yet (Config list / fleet registry)
  pending_note?: string
  behind?: string                // edge router without a link here: the T2 it reaches this gateway through
  verified?: boolean
  layer?: 'edge' | 'gateway' | 'upstream' | 'c2'   // column of the map, left to right
  host?: string | null        // NetBird name of the machine this router runs on, when this pod links to it directly
  host_port?: number | null   // only set when one host runs several routers
  link?: { sent: number; received: number; sent_per_s: number | null; received_per_s: number | null }   // this gateway's own socket to the router (edge and upstream), from the kernel; local only
  streams?: EdgeStreams | null   // UDP streams an edge router reports (cot / nvg / asterix / json), shown when its card is selected
  c2?: C2Link                    // TAK Server / SitaWare: the services that talk to it and the push/pull traffic
  neighbors: TopologyNeighbor[]
  config_status: string | null
  config_status_version: number | null
  config_status_at: string | null
  config_fields: ConfigFields | null
}

export interface EdgeStream {
  label: 'asterix' | 'cot' | 'nvg' | 'json' | 'unknown'
  source: string
  datagrams: number
  bytes: number
  bytes_per_s: number
}

export interface EdgeStreams {
  port: number | null
  age_s: number
  active: boolean      // datagrams arrived since the previous report
  reporting?: boolean  // a report arrived in the last two minutes (the port is idle when this is true and active is false)
  streams: EdgeStream[]
}

export interface C2Counter {
  frames: number
  bytes: number
  bytes_per_s: number
}

export interface C2Link {
  kind: 'tak' | 'sitaware'
  title: string
  services: { name: string; direction: 'push' | 'pull'; running: boolean }[]
  push: C2Counter   // EFDI -> C2
  pull: C2Counter   // C2 -> EFDI
}

/** The whole router config, as the API's ConfigFields gives it (api/router_config.py), also for a remote router. */
export interface ConfigFields {
  mtls_port: number
  local_tcp_port: number
  fabric_endpoint: string
  partner_namespace: string
  inbound_namespace: string
  namespace_prefix: string
  publish_prefix: string
  verify_name_on_connect: boolean
  plugins_loading_enabled: boolean
  fabric_endpoints: string[]
  swarm_endpoints: string[]
  fabric_tls_profile: string
  enable_quic: boolean
  quic_port: number
  mqtt_enabled: boolean
  mqtt_bind: string
  link_lease_ms: number
  link_keep_alive: number
  edge_routers: string[]
  trusted_peers: string[]
  partners: string[]
  upstream_limits: string[]
  share_keys: string[]
  gateway_peers: string[]
}

export interface TopologyNeighbor {
  router_zid: string
  whatami: string
  link_count: number | null
  protocols: string[]
}

export interface TopologyTransportEdge {
  source: string
  target: string
  protocols: string[]
  ports?: number[]   // listening port of a link this pod dialled; edge links have none
  observers: string[]
}

export interface TopologyResponse {
  nodes: TopologyNode[]
  transport_edges: TopologyTransportEdge[]
  generated_at: number
  publish_interval_s: number
  stale_after_s: number
}

export interface TreeNode extends TopologyNode {
  childNodes: TreeNode[]
  depth: number
}

/** The NetBird DNS name of a router (the name the devices are noted under), falling back to its namespace when NetBird did not name it. */
export function netbirdName(nodes: TopologyNode[], namespace: string | null | undefined): string {
  if (!namespace) return 'Local root'
  const node = nodes.find((n) => n.namespace === namespace)
  return node?.host ? `${node.host}${node.host_port ? `:${node.host_port}` : ''}` : namespace
}

export async function fetchTopology(): Promise<TopologyResponse> {
  const topology = await apiJson<TopologyResponse>('/api/topology')
  // Local dev preview only: with no routers reported, show a sample so the map can be looked at. Dropped from production builds.
  if (import.meta.env.DEV && topology.nodes.length === 0) {
    const { demoTopology } = await import('@/lib/topologyDemo')
    return demoTopology()
  }
  if (import.meta.env.DEV && new URLSearchParams(window.location.search).get('upstream')) {
    const { withDemoUpstream } = await import('@/lib/topologyDemo')
    return withDemoUpstream(topology)
  }
  return topology
}

/** Reconstruct a stable forest without dropping orphans or cyclic bad data. */
export function buildTree(nodes: TopologyNode[]): {
  roots: TreeNode[]
  byNamespace: Map<string, TreeNode>
} {
  const byNamespace = new Map<string, TreeNode>()
  for (const node of nodes) {
    byNamespace.set(node.namespace, { ...node, childNodes: [], depth: 0 })
  }

  function parentWouldCycle(node: TreeNode, parent: TreeNode): boolean {
    const visited = new Set<string>([node.namespace])
    let current: TreeNode | undefined = parent
    while (current) {
      if (visited.has(current.namespace)) return true
      visited.add(current.namespace)
      current = current.parent_namespace
        ? byNamespace.get(current.parent_namespace)
        : undefined
    }
    return false
  }

  const roots: TreeNode[] = []
  for (const node of byNamespace.values()) {
    const parent = node.parent_namespace
      ? byNamespace.get(node.parent_namespace)
      : undefined
    if (parent && !parentWouldCycle(node, parent)) {
      parent.childNodes.push(node)
    } else {
      roots.push(node)
    }
  }

  const visited = new Set<string>()
  const visit = (node: TreeNode, depth: number) => {
    if (visited.has(node.namespace)) return
    visited.add(node.namespace)
    node.depth = depth
    node.childNodes.sort((a, b) => a.namespace.localeCompare(b.namespace))
    for (const child of node.childNodes) visit(child, depth + 1)
  }
  roots.sort((a, b) => a.namespace.localeCompare(b.namespace))
  for (const root of roots) visit(root, 0)

  // Defensive fallback for a malformed graph that escaped the cycle check.
  for (const node of byNamespace.values()) {
    if (!visited.has(node.namespace)) {
      roots.push(node)
      visit(node, 0)
    }
  }
  return { roots, byNamespace }
}
