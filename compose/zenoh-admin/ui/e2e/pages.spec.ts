import { expect, test } from '@playwright/test'
import { stubApi, fail } from './stub'
import { healthy, otherPages } from './fixtures'

test('F13: deactivating an admin asks first', async ({ page }) => {
  const api = await stubApi(page, 'superadmin', otherPages)
  await page.goto('/admin-users')
  await page.getByRole('row', { name: /second/ }).getByRole('button', { name: 'Deactivate' }).click()
  const dialog = page.getByRole('dialog', { name: 'Deactivate second?' })
  await expect(dialog).toBeVisible()
  expect(api.calls.filter(c => c.method === 'PATCH')).toHaveLength(0)
  await dialog.getByRole('button', { name: 'Cancel' }).click()
  await expect(dialog).toHaveCount(0)
  await page.getByRole('row', { name: /second/ }).getByRole('button', { name: 'Deactivate' }).click()
  await page.getByRole('dialog').getByRole('button', { name: 'Deactivate' }).click()
  await expect.poll(() => api.calls.filter(c => c.method === 'PATCH').map(c => c.body)).toEqual([{ is_active: false }])
})

test('F6: New Admin and Add application are dialogs that close on Escape', async ({ page }) => {
  await stubApi(page, 'superadmin', otherPages)
  for (const [path, button] of [['/admin-users', 'New Admin'], ['/apps', 'Add application']]) {
    await page.goto(path)
    await page.getByRole('button', { name: button }).click()
    const dialog = page.getByRole('dialog')
    await expect(dialog).toBeVisible()
    expect(await page.evaluate(() => !!document.activeElement?.closest('dialog[open]'))).toBe(true)
    await page.keyboard.press('Escape')
    await expect(dialog).toHaveCount(0)
    await expect(page.getByRole('button', { name: button })).toBeFocused()
  }
})

test('F7: application edit and remove show without a pointer over the tile', async ({ page }) => {
  await stubApi(page, 'superadmin', otherPages)
  await page.goto('/apps')
  await expect(page.getByRole('button', { name: 'Edit Proxmox' })).toBeVisible()
  await expect(page.getByRole('button', { name: 'Remove Proxmox' })).toBeVisible()
})

test('F7, F26: a fleet job can be stopped from the keyboard and the answer is not an error', async ({ page }) => {
  const api = await stubApi(page, 'superadmin', otherPages)
  await page.goto('/edge-routers')
  await page.getByRole('tab', { name: 'Commands' }).click()
  const stop = page.getByRole('button', { name: /^\s*stop/i })
  await stop.focus()
  await page.keyboard.press('Enter')
  await expect.poll(() => api.calls.some(c => c.path === '/api/fleet/jobs/j1/stop')).toBe(true)
  await expect(page.locator('[data-sonner-toast][data-type="error"]', { hasText: 'Stop requested' })).toHaveCount(0)
  await expect(page.locator('[data-sonner-toast]', { hasText: 'Stop requested' })).toBeVisible()
})

for (const [path, key] of [['/changes', 'GET /api/config-revisions'], ['/runtime', 'GET /api/runtime'], ['/edge-routers', 'GET /api/fleet/jobs']]) {
  test(`F17: a failing poll on ${path} notifies once`, async ({ page }) => {
    const api = await stubApi(page, 'superadmin', { ...otherPages, [key]: fail() })
    await page.goto(path)
    const mine = () => api.calls.filter(c => `${c.method} ${c.path}` === key).length
    await expect.poll(mine, { timeout: 20_000 }).toBeGreaterThanOrEqual(3)
    await expect(page.locator('[data-sonner-toast]', { hasText: 'host control agent' })).toHaveCount(1)
    await page.getByRole('button', { name: 'Notifications' }).click()
    await expect(page.getByTestId('notification').filter({ hasText: 'host control agent' })).toHaveCount(1)
  })
}

test('F16: branding cannot be saved before it has loaded', async ({ page }) => {
  const api = await stubApi(page, 'superadmin', { 'GET /api/branding': fail(500, 'database is down') })
  await page.goto('/ui-settings')
  await expect(page.getByRole('button', { name: 'Save branding' })).toBeDisabled()
  await expect(page.getByRole('button', { name: 'Retry' })).toBeVisible()
  expect(api.calls.filter(c => c.method === 'PUT')).toHaveLength(0)
})

test('F16: a refused logo upload does not report success', async ({ page }) => {
  await stubApi(page, 'superadmin', { 'POST /api/branding/logo': fail(415, 'Only PNG or JPEG images') })
  await page.goto('/ui-settings')
  await page.locator('input[type=file]').setInputFiles({ name: 'logo.png', mimeType: 'image/png', buffer: Buffer.from('x') })
  await expect(page.locator('[data-sonner-toast]', { hasText: 'Only PNG or JPEG images' })).toBeVisible()
  await expect(page.locator('[data-sonner-toast]', { hasText: 'Logo updated' })).toHaveCount(0)
})

test('F27: an unreadable brand colour is warned about', async ({ page }) => {
  await stubApi(page, 'superadmin', {})
  await page.goto('/ui-settings')
  await expect(page.getByText(/hard to read/)).toHaveCount(0)
  await page.getByLabel('Accent colour', { exact: true }).fill('#ffd500')
  await expect(page.getByText(/hard to read/)).toBeVisible()
})

test('F8: TAK server rows have named inputs', async ({ page }) => {
  await stubApi(page, 'superadmin', { ...healthy, ...otherPages, 'GET /api/tak-servers': [] })
  await page.goto('/runtime')
  await page.getByRole('tab', { name: 'Integrations' }).click()
  await page.getByRole('button', { name: /add/i }).first().click()
  const unnamed = await page.locator('main input:not([type=hidden]), main select').evaluateAll(els =>
    els.filter(el => !(el as HTMLInputElement).labels?.length && !el.getAttribute('aria-label')).map(el => el.outerHTML.slice(0, 120)))
  expect(unnamed).toEqual([])
})
