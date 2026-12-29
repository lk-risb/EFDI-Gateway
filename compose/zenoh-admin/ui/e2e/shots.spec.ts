import { test } from '@playwright/test'
import { stubApi } from './stub'
import { certPage, configPage, fleetPage, flowPage, healthy, otherPages, publishPage, runtimePage, topicsPage } from './fixtures'

// Screenshots for review, not a test: SHOTS=<folder> SHOT_TAG=before|after pnpm exec playwright test shots
const dir = process.env.SHOTS
test.skip(!dir, 'set SHOTS to a folder')

const troubled = {
  ...healthy,
  'GET /api/health': { ...(healthy['GET /api/health'] as object), services: [{ name: 'zenoh-router', status: 'running', health: 'unhealthy' }, { name: 'zenoh-admin', status: 'running', health: 'healthy' }, { name: 'zenoh-admin-db', status: 'exited', health: 'none' }] },
  'GET /api/pki/status': { policy_signer: { days_left: 6 } },
  'GET /api/fleet/pending': { waiting: [{ name: 'site-c-edge' }], stale: ['xx/org/unit/site-b-edge'], stale_edge_days: 14 },
}

const records = {
  ...healthy, ...otherPages,
  'GET /api/audit-log': { entries: [{ id: '1', username: 'operator', action: 'session_ended_by_sso', detail: null, timestamp: '2026-01-01T00:00:00Z' }] },
  'GET /api/runtime/catalog': runtimePage['GET /api/runtime/catalog'],
}
const gatewayUp = { ...healthy, ...fleetPage }
const PAGES: [string, string, Record<string, unknown>, string?][] = [
  ['dashboard', '/', troubled], ['router-settings', '/router-settings', configPage],
  ['edge-routers', '/edge-routers', gatewayUp], ['gateways', '/gateways', gatewayUp], ['runtime', '/runtime', { ...healthy, ...runtimePage }],
  ['topology', '/topology', healthy], ['flow', '/flow', { ...healthy, ...flowPage, ...topicsPage }],
  ['certificates', '/certificates', { ...healthy, ...certPage, 'GET /api/certs/bootstrap/status': { bootstrap: false } }], ['publish-builder', '/publish-builder', { ...healthy, ...publishPage }],
  ['logs', '/logs', records], ['audit-log', '/audit-log', records], ['shell', '/shell', healthy], ['admin-users', '/admin-users', records],
  ['ui-settings', '/ui-settings', healthy], ['apps', '/apps', records],
]

for (const [name, path, answers] of PAGES)
  for (const width of [1440, 390])
    for (const theme of ['light', 'dark'])
      test(`${name} ${width} ${theme}`, async ({ page }) => {
        await page.setViewportSize({ width, height: 900 })
        await page.addInitScript(t => localStorage.setItem('zenoh-admin-theme', JSON.stringify({ state: { theme: t }, version: 0 })), theme)
        await stubApi(page, 'superadmin', answers)
        await page.goto(path)
        await page.waitForTimeout(1500)
        // The page scrolls inside <main>: grow the window to the content so the shot holds all of it.
        const height = await page.evaluate(() => (document.querySelector('main')?.scrollHeight ?? 900))
        await page.setViewportSize({ width, height: Math.max(900, height) })
        await page.waitForTimeout(500)
        await page.screenshot({ path: `${dir}/${process.env.SHOT_TAG}-${name}-${width}-${theme}.png` })
        const tabs = page.locator('main [role="tablist"] [role="tab"]')
        for (const tab of (await tabs.all()).slice(1)) {
          await page.setViewportSize({ width, height: 900 })
          await tab.click()
          await page.waitForTimeout(400)
          await page.setViewportSize({ width, height: Math.max(900, await page.evaluate(() => document.querySelector('main')?.scrollHeight ?? 900)) })
          const id = (await tab.innerText()).toLowerCase().replace(/\W+/g, '-')
          await page.screenshot({ path: `${dir}/${process.env.SHOT_TAG}-${name}+${id}-${width}-${theme}.png` })
        }
      })
