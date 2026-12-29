import test from 'node:test'
import assert from 'node:assert/strict'
import { canOpen, modeFor, pageTitle, sidebar } from './nav.ts'

const paths = (role: string) => sidebar('efdi', role).flatMap(g => g.entries.map(e => e.to))

test('the sidebar shows only pages the role may open', () => {
  assert.ok(paths('readonly').includes('/flow'))   // the Topics tab is for every role; the live tabs are not (e2e/flow.spec.ts)
  assert.ok(!paths('readonly').includes('/router-settings'))
  assert.ok(paths('readonly').includes('/'))
  assert.ok(paths('admin').includes('/flow'))
  assert.ok(paths('admin').includes('/router-settings'))
  assert.ok(!paths('admin').includes('/admin-users'))
  assert.ok(paths('superadmin').includes('/admin-users'))
  for (const role of ['readonly', 'admin', 'superadmin']) for (const path of paths(role)) assert.ok(canOpen(path, role), `${role} ${path}`)
})

test('single sign-on users are not offered the shell', () => {
  assert.equal(canOpen('/shell', 'superadmin', 'oidc'), false)
  assert.ok(!sidebar('efdi', 'superadmin', 'oidc').flatMap(g => g.entries.map(e => e.to)).includes('/shell'))
})

test('the sidebar label and the page title are the same words', () => {
  for (const group of sidebar('efdi', 'superadmin')) for (const entry of group.entries) assert.equal(entry.label, pageTitle(entry.to))
  assert.equal(pageTitle('/router-settings'), 'Router settings')
})

test('the sidebar mode follows the page; a page in both modes keeps the current one', () => {
  assert.equal(modeFor('/', 'cluster'), 'efdi')
  assert.equal(modeFor('/cluster', 'efdi'), 'cluster')
  assert.equal(modeFor('/apps', 'cluster'), 'cluster')
  assert.equal(modeFor('/apps', 'efdi'), 'efdi')
})

test('there is no page that builds a test script', () => {
  for (const role of ['readonly', 'admin', 'superadmin']) assert.ok(!paths(role).includes('/publish-builder'))
})
