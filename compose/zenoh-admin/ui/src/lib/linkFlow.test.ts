import test from 'node:test'
import assert from 'node:assert/strict'
import { linkFlow } from './linkFlow.ts'

const gateway = {}
const router = (sent_per_s: number | null, received_per_s: number | null) => ({ link: { sent: 1, received: 1, sent_per_s, received_per_s } })
const c2 = (push: number, pull: number) => ({ c2: { push: { bytes_per_s: push }, pull: { bytes_per_s: pull } } })

test('the dashes follow the data, whichever end the link names first', () => {
  assert.deepEqual(linkFlow(gateway, router(10_000, 30)), { towardsTarget: true, out: 10_000, in: 30 })
  assert.deepEqual(linkFlow(router(10_000, 30), gateway), { towardsTarget: false, out: 10_000, in: 30 })
  assert.deepEqual(linkFlow(gateway, router(30, 10_000)), { towardsTarget: false, out: 30, in: 10_000 })
  assert.deepEqual(linkFlow(router(30, 10_000), gateway), { towardsTarget: true, out: 30, in: 10_000 })
})

test('a C2 link uses its push and pull figures', () => {
  assert.deepEqual(linkFlow(gateway, c2(2100, 60)), { towardsTarget: true, out: 2100, in: 60 })
  assert.deepEqual(linkFlow(gateway, c2(0, 60)), { towardsTarget: false, out: 0, in: 60 })
})

test('a C2 system that gets our picture is drawn as fed, also when more comes back', () => {
  // TAK Server sends our own tracks back to us; SitaWare's own drawings can be far bigger than our picture
  assert.deepEqual(linkFlow(gateway, c2(24_836, 26_001)), { towardsTarget: true, out: 24_836, in: 26_001 })
  assert.deepEqual(linkFlow(c2(24_836, 26_001), gateway), { towardsTarget: false, out: 24_836, in: 26_001 })
})

test('nothing moves on a link that is quiet or has no figures', () => {
  for (const other of [router(0, 0), router(null, null), c2(0, 0), {}]) assert.equal(linkFlow(gateway, other), null)
})
