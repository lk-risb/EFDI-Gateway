import { test } from 'node:test'
import assert from 'node:assert/strict'
import { codeMessage, endedMessage } from './signin.ts'

test('only an ended session gets a sentence', () => {
  assert.equal(endedMessage('Single sign-on ended this session'), 'Single sign-on ended this session. Sign in again.')
  assert.equal(endedMessage('No refresh token'), null)
  assert.equal(endedMessage(undefined), null)
})

test('an unknown code is never echoed', () => {
  assert.equal(codeMessage('__proto__'), 'Sign-in failed. Try again.')
  assert.equal(codeMessage(null), '')
})
