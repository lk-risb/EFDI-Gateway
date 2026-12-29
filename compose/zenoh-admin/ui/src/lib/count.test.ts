import test from 'node:test'
import assert from 'node:assert/strict'
import { countText } from './count.ts'

test('one of something is singular', () => {
  assert.equal(countText(1, 'users'), '1 user')
  assert.equal(countText(1, 'entries'), '1 entry')
  assert.equal(countText(1, 'local identities'), '1 local identity')
  assert.equal(countText(0, 'users'), '0 users')
  assert.equal(countText(2, 'jobs'), '2 jobs')
  assert.equal(countText(1, 'registered'), '1 registered')
})
