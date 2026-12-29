import { expect, test } from '@playwright/test'
import { fail, stubApi } from './stub'
import { flowPage, healthy, topicsPage } from './fixtures'
import { lowContrast, setTheme, sidewaysScroll, smallTargets, unnamed } from './a11y'

test('F3, F17: failed loads are errors, not "nothing moved" or zeros', async ({ page }) => {
  await stubApi(page, 'superadmin', { ...healthy, ...Object.fromEntries(Object.keys(flowPage).map(k => [k, fail()])) })
  await page.goto('/flow')
  for (const [name, retries] of [['Live', 1], ['Latency and peers', 2], ['Bandwidth and history', 3]] as const) {
    await page.getByRole('tab', { name, exact: true }).click()
    await expect(page.getByRole('button', { name: 'Retry' }), name).toHaveCount(retries)
  }
  for (const text of [/No stage has reported/, /No peer has sent/, /Nothing has moved/, /No hours stored/, /No hourly history/, /No edge routers are listed/, /Waiting for traffic/]) await expect(page.getByText(text)).toHaveCount(0)
  await expect(page.getByText('0.0', { exact: true })).toHaveCount(0)
  await page.waitForTimeout(6500)
  expect(await page.locator('[data-sonner-toast]').count()).toBeLessThanOrEqual(1)
})

test('F5, F7, F8, F10, F24: live traffic at 390 px', async ({ page }) => {
  await page.setViewportSize({ width: 390, height: 844 })
  for (const theme of ['light', 'dark'] as const) {
    await setTheme(page, theme)
    await stubApi(page, 'superadmin', { ...healthy, ...flowPage, ...topicsPage })
    await page.goto('/flow')
    const tab = (name: string) => page.getByRole('tab', { name, exact: true }).click()
    const sound = async (name: string) => {
      expect(await unnamed(page), name).toEqual([])
      expect(await smallTargets(page), name).toEqual([])
      expect(await sidewaysScroll(page), name).toBeLessThanOrEqual(0)
      expect(await lowContrast(page), `${theme} ${name}`).toEqual([])
    }
    await expect(page.getByRole('region', { name: 'Events' })).toBeVisible()
    await sound('live')
    await tab('Latency and peers')
    await expect(page.getByText('xx-partner')).toBeVisible()
    await sound('latency')
    await tab('Bandwidth and history')
    await expect(page.getByRole('button', { name: '60 s', exact: true })).toHaveCount(0)
    await expect(page.getByRole('button', { name: '1 min', exact: true })).toHaveAttribute('aria-pressed', 'true')
    await expect(page.getByRole('combobox', { name: 'History period' })).toBeVisible()
    await sound('bandwidth')
  }
})

test('one page for what is flowing: the old topics address opens its Topics tab', async ({ page }) => {
  await stubApi(page, 'superadmin', { ...healthy, ...flowPage, ...topicsPage })
  await page.goto('/topics')
  await expect(page).toHaveURL(/\/flow\?tab=topics$/)
  await expect(page.getByRole('tab', { name: 'Topics' })).toHaveAttribute('aria-selected', 'true')
  await expect(page.getByRole('tablist', { name: 'Traffic sections' }).getByRole('tab')).toHaveText(['Live', 'Latency and peers', 'Bandwidth and history', 'Topics'])
  await expect(page.getByRole('region', { name: 'Registered contracts' })).toBeVisible()
})

test('F29: a readonly user sees the topics only and calls no admin API', async ({ page }) => {
  const api = await stubApi(page, 'readonly', { ...healthy, ...topicsPage })
  await page.goto('/flow')
  await expect(page.getByRole('region', { name: 'Registered contracts' })).toBeVisible()
  await expect(page.getByRole('tablist', { name: 'Traffic sections' }).getByRole('tab')).toHaveText(['Topics'])
  await page.waitForTimeout(3000)
  expect(api.calls.filter(c => /^\/api\/(flow|latency|peers)/.test(c.path))).toEqual([])
})
