import { expect, test, type Page } from '@playwright/test'
import { fail, stubApi } from './stub'
import { healthy } from './fixtures'
import { lowContrast, setTheme, sidewaysScroll, smallTargets, unnamed } from './a11y'

const base = { router_zid: '5f0c8a1b', children: [], healthy: true, online: true, last_seen_seconds: 1, neighbors: [], config_status: null, config_status_version: null, config_status_at: null, config_fields: null }
const gateway = { ...base, namespace: 'xx/org/unit/gateway1', parent_namespace: null, role: 'hq', layer: 'gateway' }
const edge = { ...base, namespace: 'xx/org/unit/site-a-edge', parent_namespace: gateway.namespace, role: 'pod', layer: 'edge',
  streams: { port: 50000, age_s: 1, active: true, reporting: true, streams: [{ label: 'cot', source: '192.0.2.1', datagrams: 3, bytes: 100, bytes_per_s: 1 }] } }
const map = { nodes: [gateway, edge], transport_edges: [{ source: edge.namespace, target: gateway.namespace, protocols: ['tls'], observers: [] }] }
const topologyPages = { ...healthy, 'GET /api/topology': map, 'GET /api/device-labels': { labels: {} } }
const open = async (page: Page, path: string, overrides = {}, role: 'superadmin' | 'readonly' = 'superadmin') => {
  const api = await stubApi(page, role, { ...topologyPages, ...overrides })
  await page.goto(path)
  return api
}

test('the old network address opens the one map page', async ({ page }) => {
  await open(page, '/network')
  await expect(page).toHaveURL(/\/topology$/)
  await expect(page.getByRole('heading', { level: 1, name: 'Topology' })).toBeVisible()
})

test('what the network page showed is on the map page', async ({ page }) => {
  const reported = { ...edge, verified: true, config_status: 'applied', config_status_version: 4 }
  await open(page, '/topology', { 'GET /api/topology': { ...map, nodes: [gateway, reported, { ...edge, namespace: 'xx/org/unit/site-b-edge', router_zid: '1b', pending: 'listed', online: false }] } })
  await expect(page.locator('main')).toContainText('3 routers')
  await expect(page.locator('main')).toContainText('2 healthy')
  await expect(page.locator('main')).toContainText('1 pending edge')
  await page.getByRole('button', { name: 'Layers' }).click()
  await page.getByRole('button', { name: /site-a-edge/ }).press('Enter')
  const details = page.locator('main aside')
  for (const text of ['identity verified', 'Role', 'pod', 'applied · v4', 'Zenoh ID', 'Last seen', 'Parent']) await expect(details).toContainText(text)
})

test('a map that stops loading says how old it is', async ({ page }) => {
  let calls = 0
  await open(page, '/topology', { 'GET /api/topology': () => (++calls > 2 ? { status: 503, body: { detail: 'The router is silent' } } : { body: map }) })
  await expect(page.getByText(/Not updated since/)).toBeVisible({ timeout: 20_000 })
})

for (const path of ['/topology']) {
  test(`F3, F17: ${path} shows a failed topology as an error, once`, async ({ page }) => {
    await open(page, path, { 'GET /api/topology': fail() })
    await expect(page.getByRole('button', { name: 'Retry' })).toBeVisible()
    for (const text of [/0 healthy/, /not reported itself/, /0 (of 0 )?routers/, /No routers discovered/]) await expect(page.getByText(text)).toHaveCount(0)
    await page.waitForTimeout(11000)     // two more polls
    expect(await page.locator('[data-sonner-toast]').count()).toBeLessThanOrEqual(1)
  })
}

test('F3: the one-router command does not depend on the topology', async ({ page }) => {
  await open(page, '/edge-routers', { 'GET /api/topology': fail() })
  await page.getByRole('tab', { name: 'Commands' }).click()
  await expect(page.getByRole('button', { name: 'Send' })).toBeVisible()
})

test('F7: a router in the map takes the keyboard and the map lets it be read', async ({ page }) => {
  await open(page, '/topology')
  await page.getByRole('button', { name: 'Layers' }).click()
  await expect(page.getByRole('button', { name: 'Layers' })).toHaveAttribute('aria-pressed', 'true')
  await expect(page.getByRole('group', { name: /Router topology/ })).toBeVisible()
  const card = page.getByRole('button', { name: /site-a-edge/ })
  await card.focus()
  await page.keyboard.press('Enter')
  await expect(page.getByRole('heading', { name: /site-a-edge/, level: 2 })).toBeVisible()
})

test('F29: a readonly user does not call admin-only APIs from the map', async ({ page }) => {
  const api = await open(page, '/topology', {}, 'readonly')
  await page.getByRole('button', { name: /site-a-edge, online/ }).first().press('Enter')
  await expect(page.getByText(/Live traffic needs an admin/)).toBeVisible()
  expect(api.calls.filter(c => /^\/api\/(flow|fleet)/.test(c.path))).toEqual([])
})

test('F3: traffic figures that did not load are an error', async ({ page }) => {
  await open(page, '/topology', { 'GET /api/flow/summary': fail(), 'GET /api/fleet/routers': fail() })
  await expect(page.getByRole('button', { name: 'Retry' })).toBeVisible()
})

for (const path of ['/topology']) {
  test(`F5, F8, F10, F24: ${path} with a router open at 390 px`, async ({ page }) => {
    await page.setViewportSize({ width: 390, height: 844 })
    for (const theme of ['light', 'dark'] as const) {
      await setTheme(page, theme)
      await open(page, path)
      await expect(page.getByRole('button', { name: 'Close details' })).toBeVisible()
      expect(await unnamed(page)).toEqual([])
      expect(await smallTargets(page)).toEqual([])
      expect(await sidewaysScroll(page)).toBeLessThanOrEqual(0)
      expect(await lowContrast(page), theme).toEqual([])
      await page.getByRole('button', { name: 'Close details' }).click()
      await expect(page.getByRole('button', { name: 'Transport links' })).toBeVisible()
      await page.getByRole('button', { name: 'Upstream' }).first().click()     // a switched-off layer must stay readable
      expect(await lowContrast(page), theme).toEqual([])
      await page.getByRole('button', { name: /site-a-edge/ }).press('Enter')
      await expect(page.getByRole('region', { name: 'UDP streams' })).toBeVisible()
      expect(await unnamed(page)).toEqual([])
      expect(await smallTargets(page)).toEqual([])
      expect(await sidewaysScroll(page)).toBeLessThanOrEqual(0)
      expect(await lowContrast(page), theme).toEqual([])
    }
  })
}

test('the dashes of a link follow the data, not the order of the names', async ({ page }) => {
  const upstream = { ...base, router_zid: 'aa11', namespace: 'aa/first-by-name', parent_namespace: null, role: 'peer', layer: 'upstream', link: { sent: 1, received: 1, sent_per_s: 10_000, received_per_s: 30 } }
  const quiet = { ...upstream, router_zid: 'aa22', namespace: 'aa/quiet', link: { sent: 1, received: 1, sent_per_s: 0, received_per_s: 0 } }
  const link = (source: string) => ({ source, target: gateway.namespace, protocols: ['tls'], observers: [] })
  const open_with = (rates: object) => open(page, '/topology', { 'GET /api/topology': { nodes: [gateway, { ...upstream, ...rates }, quiet], transport_edges: [link(upstream.namespace), link(quiet.namespace)] } })
  const moving = page.locator('path.topology-edge-live')

  await open_with({})
  await page.getByRole('button', { name: 'Layers' }).click()
  await expect(moving).toHaveCount(1)                                       // the quiet link stands still
  await expect(moving).toHaveCSS('animation-direction', 'reverse')          // the line starts at the router, the data goes to it
  await expect(moving.locator('title')).toHaveText(/sends 10\.0 kB\/s, receives 30 B\/s/)

  await open_with({ link: { sent: 1, received: 1, sent_per_s: 30, received_per_s: 10_000 } })
  await page.getByRole('button', { name: 'Layers' }).click()
  await expect(moving).toHaveCSS('animation-direction', 'normal')
})
