import test from 'node:test'
import assert from 'node:assert/strict'
import { contrast, readabilityWarning } from './contrast.ts'

test('contrast ratio follows WCAG', () => {
  assert.equal(Math.round(contrast('#000000', '#ffffff')!), 21)
  assert.equal(contrast('#ffffff', '#ffffff'), 1)
  assert.equal(contrast('not a colour', '#ffffff'), null)
})

test('a brand colour that makes button text or links unreadable is warned about', () => {
  assert.equal(readabilityWarning('#004990', '#ffffff'), null)
  assert.match(readabilityWarning('#ffd500', '#ffffff')!, /hard to read/)
})
