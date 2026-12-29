import test from 'node:test'
import assert from 'node:assert/strict'
import { changedFields, withoutName } from './configDiff.ts'

test('lists what changed, with added and removed list entries', () => {
  const before = { mtls_port: 7447, edge_routers: ['a-edge', 'b-edge'], enable_quic: false }
  assert.deepEqual(changedFields(before, { ...before }), [])
  assert.deepEqual(changedFields(before, { mtls_port: 7500, edge_routers: ['a-edge', 'c-edge'], enable_quic: true }), [
    'Local mTLS port: 7447 to 7500', 'Edge routers: added c-edge; removed b-edge', 'QUIC listener: off to on',
  ])
  assert.deepEqual(changedFields({ e: ['x', 'y'] }, { e: ['y', 'x'] }), ['e: order changed'])
})

test('a cut name leaves the partner and edge lists, scope or path included', () => {
  const fields = { partners: ['peer-xx: air/**', 'peer-yy'], edge_routers: ['xx/unit/a-edge', 'xx/unit/b-edge'] }
  assert.deepEqual(withoutName(fields, 'partner', 'peer-xx').partners, ['peer-yy'])
  assert.deepEqual(withoutName(fields, 'edge', 'a-edge').edge_routers, ['xx/unit/b-edge'])
})
