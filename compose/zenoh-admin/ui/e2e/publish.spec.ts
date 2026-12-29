import { expect, test } from '@playwright/test'
import { fail, stubApi } from './stub'
import { healthy, publishPage } from './fixtures'
import { lowContrast, sidewaysScroll, smallTargets, unnamed } from './a11y'

test('F3: failed defaults are an error with Retry, not an empty builder', async ({ page }) => {
  await stubApi(page, 'superadmin', { ...publishPage, 'GET /api/publish-script/defaults': fail() })
  await page.goto('/publish-builder')
  await expect(page.getByRole('alert')).toHaveCount(1)
  await expect(page.getByRole('button', { name: 'Generate Script' })).toBeDisabled()
})

test('the publish page only builds the script, and saves a filled form', async ({ page }) => {
  const api = await stubApi(page, 'superadmin', { ...healthy, ...publishPage, 'POST /api/publish-script': {} })
  await page.goto('/publish-builder')
  await expect(page.getByRole('link', { name: 'Router settings' }).last()).toBeVisible()
  await expect(page.getByLabel('Router config text')).toHaveCount(0)
  expect(api.calls.filter(c => c.path === '/api/config/rendered')).toEqual([])
  await page.getByRole('button', { name: 'Add row' }).click()
  await expect(page.getByRole('button', { name: /^Remove row/ })).toHaveCount(2)
  await page.getByRole('button', { name: 'Generate Script' }).click()
  await expect(page.getByText('Every row needs a topic')).toBeVisible()
  await page.getByRole('button', { name: 'Remove row 2' }).click()
  await page.getByRole('button', { name: 'Generate Script' }).click()
  await expect.poll(() => api.calls.filter(c => c.path === '/api/publish-script' && c.method === 'POST').length).toBe(1)
})

test('F5, F8, F10, F24: the publish page at 390 px, names and contrast', async ({ page }) => {
  await page.setViewportSize({ width: 390, height: 844 })
  await stubApi(page, 'superadmin', { ...healthy, ...publishPage })
  await page.goto('/publish-builder')
  await expect(page.getByRole('button', { name: 'Generate Script' })).toBeEnabled()
  expect(await unnamed(page)).toEqual([])
  expect(await smallTargets(page)).toEqual([])
  expect(await sidewaysScroll(page)).toBeLessThanOrEqual(0)
  expect(await lowContrast(page)).toEqual([])
})
