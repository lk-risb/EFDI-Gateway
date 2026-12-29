import { expect, test, type Page } from '@playwright/test'
import { fail, stubApi, type Answer } from './stub'
import { healthy } from './fixtures'
import { lowContrast, setTheme, sidewaysScroll, smallTargets, unnamed } from './a11y'

const at = '2026-01-01T00:00:00Z'
const pages: Record<string, Answer> = {
  'GET /api/audit-log': { entries: [{ id: '1', username: 'admin', action: 'session_ended_by_sso', detail: null, timestamp: at }] },
  'GET /api/config-revisions': [],
  'GET /api/cluster': { connected: true, nodes: [{ name: 'node-a', ready: false, cpu_percent: 1, memory_percent: 2 }], applications: [], pods: { running: 1, failing: 0 } },
  'GET /api/runtime/catalog': { services: [{ name: 'tak_layer', group: 'C2', description: '' }] },
  'GET /api/app-links': { links: [{ id: 1, name: 'Grafana', url: 'https://grafana.example.org', description: '', group: 'Cluster', icon: 'LineChart' }] },
  'GET /api/app-links/status': { status: { '1': 'down' } },
  'POST /auth/ws-ticket': { ticket: 'x' },
}
const open = async (page: Page, path: string, overrides = {}) => {
  await stubApi(page, 'superadmin', { ...healthy, ...pages, ...overrides })
  await page.goto(path)
}

for (const [path, call, lie] of [
  ['/audit-log', 'GET /api/audit-log', /No activity recorded|0 entr/],
  ['/changes', 'GET /api/config-revisions', /No managed router|No configuration revisions|^0$/],
  ['/cluster', 'GET /api/cluster', /Not connected/],
  ['/logs', 'GET /api/runtime/catalog', /lists no service/],
  ['/apps', 'GET /api/app-links', /No applications yet/],
] as const) {
  test(`F3: ${path} shows a failed load as an error`, async ({ page }) => {
    await open(page, path, { [call]: fail() })
    await expect(page.getByRole('button', { name: 'Retry' })).toBeVisible()
    await expect(page.getByText(lie)).toHaveCount(0)
  })
}

test('F32: audit actions read as words', async ({ page }) => {
  await open(page, '/audit-log')
  await expect(page.getByRole('cell', { name: 'Session ended by single sign-on' })).toBeVisible()
})

test('F37: Changes and Logs say why they are empty', async ({ page }) => {
  await open(page, '/changes', { 'GET /api/runtime/catalog': { services: [] } })
  await expect(page.getByText(/No managed router has received a configuration.*enrolled/)).toBeVisible()
  await page.goto('/logs')
  await expect(page.getByText(/The control agent lists no service/)).toBeVisible()
})

for (const [path, ready] of [['/audit-log', 'admin'], ['/changes', 'Managed router'], ['/cluster', 'node-a'], ['/logs', 'tak_layer'], ['/apps', 'Grafana']] as const) {
  test(`F5, F8, F10, F24: ${path} at 390 px`, async ({ page }) => {
    await page.setViewportSize({ width: 390, height: 844 })
    for (const theme of ['light', 'dark'] as const) {
      await setTheme(page, theme)
      await open(page, path)
      await expect(page.locator('main').getByText(ready).first()).toBeAttached()
      if (path === '/apps') { await page.getByRole('button', { name: 'Add application' }).click(); await expect(page.getByRole('dialog')).toBeVisible() }
      expect(await unnamed(page)).toEqual([])
      expect(await smallTargets(page)).toEqual([])
      expect(await sidewaysScroll(page)).toBeLessThanOrEqual(0)
      expect(await lowContrast(page), theme).toEqual([])
    }
  })
}

test('cluster node and app state is said in words, not only by colour', async ({ page }) => {
  await open(page, '/cluster')
  await expect(page.getByText('not ready')).toBeVisible()
  await page.goto('/apps')
  await expect(page.getByRole('link', { name: /Grafana.*No answer/ })).toBeVisible()
})

test('the other pages share the page frame: the main action is in the header', async ({ page }) => {
  await open(page, '/apps')
  const title = (await page.getByRole('heading', { level: 1 }).boundingBox())!
  const add = (await page.getByRole('button', { name: 'Add application' }).boundingBox())!
  expect(add.y).toBeLessThan(title.y + title.height)
  await page.goto('/audit-log')   // a header without a button: a button moves its title down a little
  await expect(page.getByRole('heading', { level: 1 })).toHaveText('Audit Logs')
  const plain = (await page.getByRole('heading', { level: 1 }).boundingBox())!
  await page.goto('/shell')
  await expect(page.getByRole('heading', { level: 1 })).toHaveText('Shell')
  const shell = (await page.getByRole('heading', { level: 1 }).boundingBox())!
  expect(Math.abs(shell.y - plain.y)).toBeLessThan(4)
})
