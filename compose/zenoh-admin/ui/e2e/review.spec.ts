import { expect, test } from '@playwright/test'
import { fail, stubApi } from './stub'
import { configPage, healthy, otherPages } from './fixtures'
import { sidewaysScroll, smallTargets } from './a11y'

const gateway = { name: 'gateway2', self: false, root: 'xx/org/unit/gateway2', reachable: true, version: 'v0.1.0', release: 'v0.1.0', on_release: true,
  services_up: 30, services_down: 1, router: true, disk_pct: 40, cert_days: 90, signer_days: 20, sync_version: 3, feeds: ['tak-server-a', 'sitaware-b'], translates: ['peer-xx'] }
const router = { target: 'xx/org/unit/site-a-edge', state: 'ok', coverage: 'live', sync: 'in sync', health: 'healthy', why: '', version: 'v0.1.0', declared: null, age_s: 5,
  uptime_s: 100, services: 3, last_update: null, intent_version: null, intent_error: null, intent_at: null, deploy_history: [] }
const feed = { feed: 'ingest/a-very-long-feed-name/air/friendly', msgs_s: 12, kbit_s: 340, peak_kbit_s: 900, topics: [], avg_kbit_s: 100, busiest_hour_kbit_s: 200, gb_per_day: 1.2 }
const wide = {
  ...healthy, ...otherPages,
  'GET /api/runtime/catalog': { services: [{ name: 'tak_layer', group: 'C2 systems', kind: 'layer', description: 'Draws tracks on a TAK server with a long description', source: 'layers/vendors/tak/a_very_long_file_name_of_the_layer.py' }] },
  'GET /api/gateway-sync/fleet': { gateways: [gateway], ops: ['now', 'rollback', 'os', 'restart', 'health'], busy: [] },
  'GET /api/fleet/routers': { declared: null, poll_every_s: 300, mock: false, routers: [router] },
  'GET /api/latency': { budget_ms: 2000, window_s: 300, stages: [{ stage: 'layer:tak/a-long-stage-name', kind: 'layer', n: 100, p50_ms: 10, p95_ms: 20, p99_ms: 30, max_ms: 40, min_ms: 1, seen_s_ago: 3 }] },
  'GET /api/flow/bandwidth': { window_s: 60, feeds: [feed], total: feed },
  'GET /api/flow/requirements': { hours: 24, feeds: [feed], total: { avg_kbit_s: 1, busiest_hour_kbit_s: 2, sum_of_peaks_kbit_s: 3, gb_per_day: 1 } },
}

for (const path of ['/edge-routers', '/gateways', '/flow', '/runtime']) {
  test(`F5, F24: ${path} at 390 px has no sideways scroll and no small target`, async ({ page }) => {
    await page.setViewportSize({ width: 390, height: 844 })
    await stubApi(page, 'superadmin', wide)
    await page.goto(path)
    const seen = path === '/edge-routers' ? router.target : path === '/gateways' ? 'xx/org/unit/gateway2' : path === '/flow' ? feed.feed : 'tak_layer'
    await expect(page.getByText(seen).first()).toBeAttached()
    expect(await sidewaysScroll(page)).toBeLessThanOrEqual(0)
    expect(await smallTargets(page)).toEqual([])
  })
}

test('F7, F6: a video tile opens from the keyboard, fits the screen, closes on Escape and gives focus back', async ({ page }) => {
  await stubApi(page, 'superadmin', { 'GET /api/streams': [{ name: 'cam1', ready: true, readers: 1 }], 'GET /api/streams/cam1/recordings': [] })
  await page.goto('/terminal')
  const tile = page.getByRole('button', { name: /Enlarge cam1/ })
  await tile.focus()
  await page.keyboard.press('Enter')
  const dialog = page.getByRole('dialog', { name: 'cam1' })
  for (const part of [dialog.locator('video'), dialog.getByRole('slider'), dialog.getByRole('button', { name: 'Close' }), dialog.getByRole('button', { name: 'LIVE' })]) {
    await expect(part).toBeInViewport({ ratio: 1 })
  }
  await page.keyboard.press('Escape')
  await expect(dialog).toHaveCount(0)
  await expect(tile).toBeFocused()
})

test('F7: a topology node opens from the keyboard', async ({ page }) => {
  await stubApi(page, 'superadmin', healthy)
  await page.goto('/')
  await page.getByRole('button', { name: /gateway1/ }).focus()
  await page.keyboard.press('Enter')
  await expect(page).toHaveURL(/\/topology$/)
})

test('what Validate found shows beside its button and goes away with the next edit', async ({ page }) => {
  await stubApi(page, 'superadmin', configPage)
  await page.goto('/router-settings')
  const bar = page.getByRole('region', { name: 'Save changes' })
  await bar.getByRole('button', { name: 'Validate' }).click()
  await expect(bar.getByText('Partner peer-xx has no reason recorded.')).toBeInViewport()
  await page.getByRole('tab', { name: 'Network' }).click()
  await page.getByLabel('Local mTLS port').fill('7500')
  await expect(page.getByText('Partner peer-xx has no reason recorded.')).toHaveCount(0)
})

test('the settings texts hold no em dash', async ({ page }) => {
  await stubApi(page, 'superadmin', configPage)
  await page.goto('/router-settings')
  await expect(page.getByRole('button', { name: 'Save and restart' })).toBeEnabled()
  expect(await page.locator('main [role=tabpanel]').evaluateAll(els => els.map(e => e.textContent).join(' ').match(/.{30}—.{30}/g))).toBeNull()
})

test('an older answer that arrives late does not replace a newer one', async ({ page }) => {
  await stubApi(page, 'superadmin', {})
  const revision = (n: number) => [{ id: `r${n}`, target_namespace: `xx/answer-${n}`, state: 'applied', source: 'ui', version: n, config_sha256: 'a'.repeat(64), detail: null, created_at: '2026-01-01T00:00:00Z' }]
  let slow = true, asked = 0, release = () => {}
  const held = new Promise<void>(resolve => { release = resolve })
  await page.route('**/api/config-revisions', async route => {
    asked++
    const old = slow
    if (old) await held
    await route.fulfill({ json: revision(old ? 1 : 2) })
  })
  await page.goto('/changes')
  await expect.poll(() => asked).toBeGreaterThan(0)
  await page.waitForTimeout(300)
  slow = false
  await page.getByRole('button', { name: 'Refresh' }).click()
  await expect(page.getByText('xx/answer-2')).toBeVisible()
  release()
  await page.waitForTimeout(500)
  await expect(page.getByText('xx/answer-2')).toBeVisible()
})

test('F22: the sign-in page has its own tab title', async ({ page }) => {
  await stubApi(page, 'superadmin', { 'POST /auth/refresh': fail(401, 'no session'), 'GET /auth/providers': {} })
  await page.goto('/login')
  await expect(page).toHaveTitle('Sign in - EFDI WebUI')
})

test('F16: after a slow or repeated branding load the form holds the saved values', async ({ page }) => {
  const saved = { org_name: 'Saved Org', accent_fill: '#aa0000', accent_fill_hover: '#aa0000', accent_text: '#ffffff', accent_ring: '#aa0000', logo_url: null }
  const api = await stubApi(page, 'superadmin', { 'GET /api/branding': fail(500, 'database is down') })
  await page.goto('/ui-settings')
  await expect(page.getByRole('button', { name: 'Save branding' })).toBeDisabled()
  api.answers['GET /api/branding'] = saved
  await page.getByRole('button', { name: 'Retry' }).click()
  await expect(page.getByRole('button', { name: 'Save branding' })).toBeEnabled()
  await expect(page.getByLabel('Accent colour', { exact: true })).toHaveValue('#aa0000')
  await expect(page.locator('main input[maxlength="64"]')).toHaveValue('Saved Org')
})

for (const [width, height] of [[1440, 900], [390, 844]]) {
  test(`a message never covers the Save bar at ${width} px`, async ({ page }) => {
    await page.setViewportSize({ width, height })
    await stubApi(page, 'superadmin', configPage)
    await page.goto('/router-settings')
    const bar = page.getByRole('region', { name: 'Save changes' })
    await bar.getByRole('button', { name: 'Validate' }).click()
    const toast = page.locator('[data-sonner-toast]')
    await expect(toast).toBeVisible()
    await page.waitForTimeout(600)      // the slide-in
    const save = (await bar.getByRole('button', { name: 'Save and restart' }).boundingBox())!
    const box = (await toast.boundingBox())!
    const apart = box.y + box.height <= save.y || box.y >= save.y + save.height || box.x + box.width <= save.x || box.x >= save.x + save.width
    expect(apart).toBe(true)
  })
}

test('integration settings cannot be saved after a failed load', async ({ page }) => {
  await stubApi(page, 'superadmin', { ...healthy, ...otherPages, 'GET /api/runtime': fail() })
  await page.goto('/runtime')
  await expect(page.locator('[data-sonner-toast]').first()).toBeVisible()
  await page.getByRole('tab', { name: 'Integrations' }).click()
  await expect(page.getByRole('button', { name: /^Save( settings| configuration)?$/ }).first()).toBeDisabled()
})
