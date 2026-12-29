import { expect, test, type Page } from '@playwright/test'
import { fail, stubApi } from './stub'
import { healthy, topicsPage } from './fixtures'
import { lowContrast, setTheme, sidewaysScroll, smallTargets, unnamed } from './a11y'

const open = async (page: Page, overrides = {}) => {
  const api = await stubApi(page, 'superadmin', { ...healthy, ...topicsPage, ...overrides })
  const native: string[] = []
  page.on('dialog', d => { native.push(d.message()); void d.dismiss() })
  await page.goto('/topics')
  return { ...api, native }
}

test('F3: a failed catalog is an error, not an empty catalog', async ({ page }) => {
  await open(page, { 'GET /api/topics': fail() })
  await expect(page.getByRole('button', { name: 'Retry' })).toBeVisible()
  for (const text of [/No topics are registered/, /No Zenoh traffic/, /Loading/, /0 registered/]) await expect(page.getByText(text)).toHaveCount(0)
})

for (const [button, question, confirm, key] of [
  [/^Unregister /, /Unregister/, 'Unregister', 'DELETE /api/topics/t1'],
  [/Register all published/, /Register 1 observed/, 'Register', 'POST /api/topics'],
] as const) {
  test(`${confirm} asks in the page`, async ({ page }) => {
    const api = await open(page)
    await page.getByRole('button', { name: button }).click()
    await page.getByRole('dialog', { name: question }).getByRole('button', { name: 'Cancel' }).click()
    expect(api.calls.filter(c => `${c.method} ${c.path}` === key)).toHaveLength(0)
    await page.getByRole('button', { name: button }).click()
    await page.getByRole('dialog').getByRole('button', { name: confirm, exact: true }).click()
    await expect.poll(() => api.calls.filter(c => `${c.method} ${c.path}` === key).length).toBe(1)
    expect(api.native).toEqual([])
  })
}

test('F5, F8, F10, F24: topics at 390 px', async ({ page }) => {
  await page.setViewportSize({ width: 390, height: 844 })
  for (const theme of ['light', 'dark'] as const) {
    await setTheme(page, theme)
    await open(page)
    await expect(page.getByRole('region', { name: 'Registered contracts' })).toBeVisible()
    expect(await unnamed(page)).toEqual([])
    expect(await smallTargets(page)).toEqual([])
    expect(await sidewaysScroll(page)).toBeLessThanOrEqual(0)
    expect(await lowContrast(page), theme).toEqual([])
  }
})
