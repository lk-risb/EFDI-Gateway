// Shapes of the live-traffic answers and the few helpers that print them.
export interface Summary {
  now: number; since: number
  events_per_s_60: number[]; bytes_per_s_60: number[]; events_per_5s_300: number[]; bytes_per_5s_300: number[]
  events_5m: number; bytes_5m: number
  groups: { group: string; events: number; bytes: number }[]
  distinct_keys_24h: number; new_keys_last_hour: number; keys_capped: boolean
  edges: { edge: string; events: number; bytes: number; last_seen: number | null; events_per_5s_300: number[] }[]
}
export interface History { hours: string[]; feeds: Record<string, number[]> }
export const HISTORY_HOURS = [24, 72, 168, 336]
export interface LatencyRow { stage: string; kind: string; n: number; p50_ms: number; p95_ms: number; p99_ms: number; max_ms: number; min_ms: number; seen_s_ago: number }
export interface LatencyView { budget_ms: number; window_s: number; stages: LatencyRow[] }
export interface BandwidthFeed { feed: string; msgs_s: number; kbit_s: number; peak_kbit_s: number; topics: { key: string; kbit_s: number }[] }
export interface BandwidthView { window_s: number; feeds: BandwidthFeed[]; total: { msgs_s: number; kbit_s: number; peak_kbit_s: number } }
export interface RequirementFeed { feed: string; msgs_s: number; avg_kbit_s: number; busiest_hour_kbit_s: number; peak_kbit_s: number; gb_per_day: number }
export interface RequirementView { hours: number; feeds: RequirementFeed[]; total: { avg_kbit_s: number; busiest_hour_kbit_s: number; sum_of_peaks_kbit_s: number; gb_per_day: number } }
export const choice = 'ml-1 min-h-6 min-w-6 underline'
export const smallButton = 'flex min-h-6 items-center gap-1 rounded border border-zinc-300 px-2 py-0.5 dark:border-white/10'
export const BANDWIDTH_WINDOWS = [10, 60, 300]
export const REQUIREMENT_HOURS = [24, 72, 168, 720]
export const KIND_TEXT: Record<string, string> = {
  fabric: 'Zenoh transport to this gateway (router stamp to now; includes any clock difference)',
  decode: 'decoder to router (track stamped, then seen on the router)',
  source: 'radar plot age when decoded (radar time of day)',
  'edge-cmd': 'signed command to an edge router and its answer (round trip)',
  layer: 'C2 layers, measured inside the layer',
  outside: 'a wait outside our stages (item age when SitaWare fetches, SitaWare\'s own poll interval): shown, not judged against the budget',
}
export const msText = (ms: number) => (ms >= 1000 ? `${(ms / 1000).toFixed(2)} s` : `${ms.toFixed(ms < 10 ? 1 : 0)} ms`)
export const kbitText = (k: number) => (k >= 1000 ? `${(k / 1000).toFixed(2)} Mbit/s` : `${k.toFixed(k < 10 ? 2 : 1)} kbit/s`)
export interface FlowEvent { seq: number; ts: number; key: string; bytes: number; fmt: string; inspectable: boolean; registered: boolean }
export interface EventDetail extends FlowEvent { text: string | null; hex: string | null; truncated: boolean }

export type PeerRow = { name: string; samples: number; bytes: number; undecoded: number; kinds: Record<string, number>; seen_s_ago: number | null }
export type PeersView = { report_age_s: number | null; max_peers: number; refused: Record<string, number>; peers: PeerRow[] }

