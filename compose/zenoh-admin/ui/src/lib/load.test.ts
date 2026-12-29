import test from 'node:test'
import assert from 'node:assert/strict'
import { failed, initialLoad, loaded, newlyFailed, phase } from './load.ts'

test('a load starts as loading, not as empty data', () => {
  assert.equal(phase(initialLoad<number[]>(), d => d.length === 0), 'loading')
})

test('a successful answer is data, or empty when it holds nothing', () => {
  assert.equal(phase(loaded([1], 5), d => d.length === 0), 'data')
  assert.equal(phase(loaded<number[]>([], 5), d => d.length === 0), 'empty')
})

test('a failure before any success is an error', () => {
  assert.equal(phase(failed(initialLoad<number>(), 'no answer')), 'error')
})

test('a failure after a success keeps the data and its time, and is stale', () => {
  const next = failed(loaded([1], 5), 'no answer')
  assert.equal(phase(next), 'stale')
  assert.deepEqual(next.data, [1])
  assert.equal(next.updatedAt, 5)
})

test('only the change from working to failing is news', () => {
  const ok = loaded(1, 5)
  const bad = failed(ok, 'no answer')
  assert.equal(newlyFailed(ok, bad), true)
  assert.equal(newlyFailed(bad, failed(bad, 'no answer')), false)
  assert.equal(newlyFailed(initialLoad<number>(), failed(initialLoad<number>(), 'x')), true)
  assert.equal(newlyFailed(bad, loaded(2, 9)), false)
})
