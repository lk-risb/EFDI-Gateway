import { LoadView } from '@/components/ui/load-view'
import { useLoad } from '@/hooks/useLoad'
import { apiJson } from '@/lib/api'
import { LatencyPanel, PeersPanel } from './panels'
import type { LatencyView, PeersView } from './types'

export function LatencyTab() {
  // The panels say their own errors, so no toast for each poll.
  const latency = useLoad(() => apiJson<LatencyView>('/api/latency'), { every: 3000, quiet: true })
  const peers = useLoad(() => apiJson<PeersView>('/api/peers'), { every: 3000, quiet: true })
  return (
    <>
      <LatencyPanel view={latency.load.data} state={<LoadView load={latency.load} onRetry={() => void latency.reload()}>{() => null}</LoadView>} />
      <PeersPanel view={peers.load.data} state={<LoadView load={peers.load} onRetry={() => void peers.reload()}>{() => null}</LoadView>} />
    </>
  )
}
