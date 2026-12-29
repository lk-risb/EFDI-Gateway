import type { TopologyNode } from './topology.ts'

export const bytesText = (n: number) => (n >= 1e6 ? `${(n / 1e6).toFixed(1)} MB` : n >= 1e3 ? `${(n / 1e3).toFixed(1)} kB` : `${Math.round(n)} B`)
export const rateText = (n: number | null) => (n === null ? '–' : `${bytesText(n)}/s`)

type End = {
  link?: Pick<NonNullable<TopologyNode['link']>, 'sent_per_s' | 'received_per_s'>
  c2?: { push: { bytes_per_s: number }; pull: { bytes_per_s: number } }
}

/** Which way data moves on a link now (a router: the way of most data; a C2 system: towards it when we send), in bytes per second as the gateway sees it. The figures are on the far end's node;
 *  null when nothing moves or nobody measures this link. */
export function linkFlow(source: End, target: End): { towardsTarget: boolean; out: number; in: number } | null {
  const measured = (end: End) => !!(end.link ?? end.c2)
  const far = measured(target) ? target : source
  const out = far.link?.sent_per_s ?? far.c2?.push.bytes_per_s ?? 0
  const received = far.link?.received_per_s ?? far.c2?.pull.bytes_per_s ?? 0
  if (!out && !received) return null
  // a C2 system is there to get our picture, and TAK Server sends our own tracks back: it is fed as soon as we send
  const toFar = far.c2 ? out > 0 : out >= received
  return { towardsTarget: toFar === (far === target), out, in: received }
}
