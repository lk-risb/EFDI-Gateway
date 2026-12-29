import { expect, test } from '@playwright/test'
import { stubApi, fail } from './stub'
import { healthy } from './fixtures'
import { lowContrast, setTheme, sidewaysScroll, smallTargets } from './a11y'

const needs = (page: import('@playwright/test').Page) => page.getByRole('region', { name: 'Needs attention' })

test('healthy data says All good', async ({ page }) => {
  await stubApi(page, 'superadmin', healthy)
  await page.goto('/')
  await expect(needs(page)).toContainText('All good')
})

test('F4: an unhealthy service is listed, linked and never green', async ({ page }) => {
  await stubApi(page, 'superadmin', { ...healthy, 'GET /api/health': { ...(healthy['GET /api/health'] as object), services: [{ name: 'zenoh-router', status: 'running', health: 'unhealthy' }] } })
  await page.goto('/')
  await expect(needs(page).getByRole('link', { name: /zenoh-router is unhealthy/ })).toBeVisible()
  await expect(needs(page)).not.toContainText('All good')
  const row = page.locator('#services li', { hasText: 'zenoh-router' })
  await expect(row).toContainText('unhealthy')
  await expect(row.locator('.bg-green-500, .text-nominal, .bg-nominal')).toHaveCount(0)
})

test('the list comes first', async ({ page }) => {
  await stubApi(page, 'superadmin', healthy)
  await page.goto('/')
  await expect(needs(page)).toBeVisible()
  const list = (await needs(page).boundingBox())!.y
  expect(list).toBeLessThan((await page.getByText('CPU', { exact: true }).boundingBox())!.y)
})

test('a failed load is a line, not "All good" and not empty data', async ({ page }) => {
  await stubApi(page, 'superadmin', { ...healthy, 'GET /api/health': fail(), 'GET /api/topology': fail(), 'GET /api/pki/status': fail() })
  await page.goto('/')
  await expect(needs(page)).toContainText('Could not load service states')
  await expect(needs(page)).toContainText('Could not load router topology')
  await expect(needs(page)).not.toContainText('All good')
  await expect(page.getByText('No routers discovered yet')).toHaveCount(0)
})

test('a refresh that fails after a success keeps the values, says since when, and notifies once', async ({ page }) => {
  const api = await stubApi(page, 'superadmin', healthy)
  await page.clock.install()
  await page.goto('/')
  await expect(needs(page)).toContainText('All good')
  api.answers['GET /api/health'] = fail()
  for (let i = 0; i < 3; i++) {
    await page.clock.runFor(5100)
    await page.waitForTimeout(200)
  }
  await expect(page.getByText(/not updated since \d/i).first()).toBeVisible()
  await expect(page.locator('#services li', { hasText: 'zenoh-router' })).toBeVisible()
  await expect(page.locator('[data-sonner-toast]')).toHaveCount(1)
})

test('readonly is not told of failed loads for pages it may not use', async ({ page }) => {
  const api = await stubApi(page, 'readonly', healthy)
  await page.goto('/')
  await expect(needs(page)).toContainText('All good')
  expect(api.calls.filter(c => c.path.startsWith('/api/fleet'))).toEqual([])
})

test('router ids and subscriptions sit in a closed Details section', async ({ page }) => {
  await stubApi(page, 'superadmin', healthy)
  await page.goto('/')
  await expect(needs(page)).toContainText('All good')
  await expect(page.getByText('Router ID')).toBeHidden()
  await page.locator('summary', { hasText: 'Details' }).click()
  await expect(page.getByText('Router ID')).toBeVisible()
  await expect(page.locator('main')).not.toContainText('not_found')
})

for (const theme of ['light', 'dark'] as const) {
  test(`warnings are readable and nothing is cut, ${theme}`, async ({ page }) => {
    await setTheme(page, theme)
    await stubApi(page, 'superadmin', { ...healthy, 'GET /api/pki/status': { policy_signer: { days_left: 6 } } })
    for (const width of [390, 1440]) {
      await page.setViewportSize({ width, height: 844 })
      await page.goto('/')
      await expect(needs(page)).toContainText('policy signer')
      await page.locator('summary', { hasText: 'Details' }).click()
      expect(await sidewaysScroll(page)).toBeLessThanOrEqual(0)
      expect(await smallTargets(page)).toEqual([])
      expect(await lowContrast(page)).toEqual([])
      const cut = await page.locator('main .truncate').filter({ hasText: /KB\/s|MB\/s/ }).count()
      expect(cut).toBe(0)
    }
  })
}
