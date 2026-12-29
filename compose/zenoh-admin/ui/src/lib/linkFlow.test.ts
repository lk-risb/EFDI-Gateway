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

test('nothing moves on a link that is quiet or has no figures', () => {
  for (const other of [router(0, 0), router(null, null), c2(0, 0), {}]) assert.equal(linkFlow(gateway, other), null)
})
