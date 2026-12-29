import type { TopologyNode, TopologyResponse } from '@/lib/topology'

// Sample topology for the local dev preview only (shown when the API reports no routers). fetchTopology() reaches this
// behind `import.meta.env.DEV`, so a production build never includes it. Names are made up and say "demo".
const base = {
  router_zid: null,
  children: [],
  healthy: true,
  online: true,
  last_seen_seconds: 3,
  reported: true,
  verified: true,
  neighbors: [],
  config_status: null,
  config_status_version: null,
  config_status_at: null,
  config_fields: null,
} satisfies Partial<TopologyNode>

const stream = (label: 'asterix' | 'cot' | 'nvg' | 'json', source: string, datagrams: number, bytes: number, bytes_per_s: number) =>
  ({ label, source, datagrams, bytes, bytes_per_s })

export function demoTopology(): TopologyResponse {
  // ?upstream=64 in the dev preview adds that many upstream routers (to look at the map at swarm scale).
  const extra = Math.min(200, Number(new URLSearchParams(window.location.search).get('upstream')) || 0)
  const gateway: TopologyNode = {
    ...base, namespace: 'DEMO/demo-gateway', role: 'hq', layer: 'gateway', parent_namespace: null,
    host: 'demo-gateway.efdi.test',
    children: ['DEMO/demo-edge-a', 'DEMO/demo-edge-b'],
  }
  const nodes: TopologyNode[] = [
    gateway,
    { ...base, namespace: 'router:demo-core-1', role: 'peer', layer: 'upstream', reported: false, verified: false, parent_namespace: null, host: 'demo-core-1.efdi.test', host_port: 7447 },
    { ...base, namespace: 'router:demo-core-2', role: 'peer', layer: 'upstream', reported: false, verified: false, parent_namespace: null, host: 'demo-core-2.efdi.test', host_port: 7448 },
    ...Array.from({ length: extra }, (_, n): TopologyNode => ({ ...base, namespace: `router:demo-swarm-${n + 1}`, role: 'peer', layer: 'upstream', reported: false, verified: false, parent_namespace: null, host: `demo-swarm-${n + 1}.efdi.test`, host_port: 7447 })),
    {
      ...base, namespace: 'DEMO/demo-edge-a', role: 'pod', layer: 'edge', parent_namespace: 'DEMO/demo-gateway', host: 'demo-edge-a.efdi.test',
      streams: {
        port: 50000, age_s: 4, active: true, reporting: true,
        streams: [stream('asterix', '10.10.10.21', 18420, 2_310_000, 5400), stream('cot', '10.10.10.31', 912, 188_000, 310)],
      },
    },
    {
      ...base, namespace: 'DEMO/demo-edge-b', role: 'pod', layer: 'edge', parent_namespace: 'DEMO/demo-gateway', host: 'demo-edge-b.efdi.test',
      healthy: false, online: false, last_seen_seconds: 400,
    },
    {
      ...base, namespace: 'c2:tak', role: 'c2', layer: 'c2', parent_namespace: 'DEMO/demo-gateway', host: 'demo-tak.efdi.test',
      c2: {
        kind: 'tak', title: 'TAK Server',
        services: [{ name: 'tak_layer', direction: 'push', running: true }, { name: 'tak-bridge', direction: 'pull', running: true }],
        push: { frames: 48210, bytes: 9_600_000, bytes_per_s: 2100 }, pull: { frames: 1320, bytes: 410_000, bytes_per_s: 60 },
      },
    },
    {
      ...base, namespace: 'c2:sitaware', role: 'c2', layer: 'c2', parent_namespace: 'DEMO/demo-gateway', host: 'demo-sitaware.efdi.test',
      c2: {
        kind: 'sitaware', title: 'SitaWare',
        services: [{ name: 'nffi_layer', direction: 'push', running: true }, { name: 'sitaware', direction: 'pull', running: false }],
        push: { frames: 9120, bytes: 3_100_000, bytes_per_s: 480 }, pull: { frames: 0, bytes: 0, bytes_per_s: 0 },
      },
    },
  ]
  return {
    nodes,
    transport_edges: [
      ...Array.from({ length: extra }, (_, n) => ({ source: 'DEMO/demo-gateway', target: `router:demo-swarm-${n + 1}`, protocols: ['tls'], ports: [7447], observers: ['DEMO/demo-gateway'] })),
      { source: 'DEMO/demo-gateway', target: 'router:demo-core-1', protocols: ['tls'], ports: [7447], observers: ['DEMO/demo-gateway'] },
      { source: 'DEMO/demo-gateway', target: 'router:demo-core-2', protocols: ['tls'], ports: [7447, 7448], observers: ['DEMO/demo-gateway'] },
      { source: 'router:demo-core-1', target: 'router:demo-core-2', protocols: ['tls'], ports: [7447], observers: ['router:demo-core-1'] },
    ],
    generated_at: Date.now() / 1000,
    publish_interval_s: 10,
    stale_after_s: 30,
  }
}

// Dev preview only: ?upstream=N adds N made-up upstream routers to whatever the API reported (look at the map at swarm scale).
export function withDemoUpstream(topology: TopologyResponse): TopologyResponse {
  const n = Math.min(200, Number(new URLSearchParams(window.location.search).get('upstream')) || 0)
  const gw = topology.nodes.find((x) => x.layer === 'gateway')?.namespace ?? topology.nodes[0]?.namespace ?? 'DEMO/demo-gateway'
  const add = Array.from({ length: n }, (_, i): TopologyNode => ({
    ...base, namespace: `router:demo-swarm-${i + 1}`, role: 'peer', layer: 'upstream', reported: false, verified: false,
    parent_namespace: null, host: `demo-swarm-${i + 1}.efdi.test`, host_port: 7447,
  }))
  const edges = add.map((x) => ({ source: gw, target: x.namespace, protocols: ['tls'], ports: [7447], observers: [gw] }))
  return { ...topology, nodes: [...topology.nodes, ...add], transport_edges: [...topology.transport_edges, ...edges] }
}
