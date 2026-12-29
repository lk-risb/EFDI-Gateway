import test from 'node:test'
import assert from 'node:assert/strict'
import { plainError } from './errors.ts'

test('raw transport errors become one sentence with a next step', () => {
  for (const raw of [
    'Host control agent unavailable: <urlopen error [Errno 111] Connection refused>',
    "Unexpected token '<', \"<html>\"... is not valid JSON",
    'Bad Gateway', 'Failed to fetch', 'Request failed (HTTP 500)', 'Internal Server Error',
  ]) {
    const text = plainError(raw)
    assert.notEqual(text, raw, raw)
    assert.doesNotMatch(text, /urlopen|Errno|token|JSON|Gateway$|HTTP \d/, raw)
    assert.match(text, /\. [A-Z].*\.$/, `two short sentences: ${text}`)
  }
})

test('a message the server wrote for the operator passes unchanged', () => {
  for (const text of ['already on the Edge routers list', 'edge_routers: each root must end in -edge', 'Invalid username or password']) {
    assert.equal(plainError(text), text)
  }
})

test('an empty message still says what to do', () => {
  assert.match(plainError('  '), /try again/i)
})
