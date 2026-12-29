import { expect, test } from '@playwright/test'
import { stubApi, fail } from './stub'
import { healthy, otherPages } from './fixtures'
import { lowContrast, setTheme, sidewaysScroll, smallTargets } from './a11y'

test('F22: the browser tab names the page and only the Shell page holds a Shell heading', async ({ page }) => {
  await stubApi(page, 'superadmin', { ...healthy, ...otherPages })
  await page.goto('/admin-users')
  await expect(page).toHaveTitle('Admin Users - EFDI WebUI')
  await expect(page.locator('h1', { hasText: 'Shell' })).toHaveCount(0)
})

test('F23: one user is "1 user"', async ({ page }) => {
  await stubApi(page, 'superadmin', { 'GET /api/admin-users': { users: [{ id: 'u1', username: 'a', role: 'admin', is_active: true, created_at: '2026-01-01T00:00:00Z' }] } })
  await page.goto('/admin-users')
  await expect(page.getByText('1 user', { exact: true })).toBeVisible()
})

test('F38: the sidebar offers only pages the role may open', async ({ page }) => {
  await stubApi(page, 'readonly', healthy)
  await page.goto('/')
  const nav = page.getByRole('navigation')
  await expect(nav.getByRole('link', { name: 'Dashboard' })).toBeVisible()
  await expect(nav.getByRole('link', { name: 'Live traffic' })).toHaveCount(1)   // its Topics tab is for every role
  await expect(nav.getByRole('link', { name: 'Router settings' })).toHaveCount(0)
})

test('F36: the sidebar follows the page after a visit to Cluster', async ({ page }) => {
  await stubApi(page, 'superadmin', { ...healthy, ...otherPages })
  await page.addInitScript(() => localStorage.setItem('efdi-mode', 'cluster'))
  await page.goto('/admin-users')
  await expect(page.getByRole('navigation').getByRole('link', { name: 'Dashboard' })).toBeVisible()
})

test('F9: Escape closes every top bar menu and returns focus to its button', async ({ page }) => {
  await stubApi(page, 'superadmin', healthy)
  await page.goto('/')
  for (const name of ['Notifications', 'Help and support', 'User menu']) {
    const button = page.getByRole('button', { name })
    await button.click()
    await expect(button).toHaveAttribute('aria-expanded', 'true')
    await page.keyboard.press('Escape')
    await expect(button).toHaveAttribute('aria-expanded', 'false')
    await expect(button).toBeFocused()
  }
})

test('F9: the closed drawer is out of the tab order, and Escape closes the open one', async ({ page }) => {
  await page.setViewportSize({ width: 390, height: 844 })
  await stubApi(page, 'superadmin', healthy)
  await page.goto('/')
  const drawer = page.locator('aside')
  await expect(drawer).toHaveJSProperty('inert', true)
  await page.getByRole('button', { name: 'Toggle menu' }).click()
  await expect(drawer).toHaveJSProperty('inert', false)
  await page.keyboard.press('Escape')
  await expect(drawer).toHaveJSProperty('inert', true)
})

test('F6, F14, F11: the profile dialog takes focus, keeps it, scrolls on a low screen, closes on Escape and returns focus', async ({ page }) => {
  await page.setViewportSize({ width: 844, height: 390 })
  await stubApi(page, 'superadmin', healthy)
  await page.goto('/')
  await page.getByRole('button', { name: 'User menu' }).click()
  await page.getByRole('button', { name: 'Profile settings' }).click()
  const dialog = page.getByRole('dialog', { name: 'User settings' })
  await expect(dialog).toBeVisible()
  const box = (await dialog.boundingBox())!
  expect(box.y).toBeGreaterThanOrEqual(0)
  expect(box.y + box.height).toBeLessThanOrEqual(390)
  for (let i = 0; i < 12; i++) {
    await page.keyboard.press('Tab')
    expect(await page.evaluate(() => !!document.activeElement?.closest('dialog') || document.activeElement === document.body)).toBe(true)
  }
  await expect(dialog.getByLabel('New username')).toBeVisible()
  await expect(dialog.getByLabel('Confirm new password')).toBeVisible()
  await page.keyboard.press('Escape')
  await expect(dialog).toHaveCount(0)
  await expect(page.getByRole('button', { name: 'User menu' })).toBeFocused()
})

test('F15: an error stays until closed, is plain, and does not cover the header', async ({ page }) => {
  await stubApi(page, 'superadmin', { 'GET /api/admin-users': fail() })
  await page.goto('/admin-users')
  const toast = page.locator('[data-sonner-toast]')
  await expect(toast).toContainText('The host control agent does not answer')
  await page.waitForTimeout(5000)
  await expect(toast).toBeVisible()
  expect((await toast.boundingBox())!.y).toBeGreaterThan(100)
  await toast.getByRole('button', { name: /close/i }).click()
  await expect(toast).toHaveCount(0)
})

for (const theme of ['light', 'dark'] as const) {
  test(`F10: text contrast, ${theme}`, async ({ page }) => {
    await setTheme(page, theme)
    await stubApi(page, 'superadmin', { ...healthy, ...otherPages })
    for (const path of ['/', '/admin-users']) {
      await page.goto(path)
      await page.waitForTimeout(800)
      expect(await lowContrast(page), path).toEqual([])
    }
  })
}

test('F5, F24: no sideways scroll at 390 px and no target under 24 px', async ({ page }) => {
  await page.setViewportSize({ width: 390, height: 844 })
  await stubApi(page, 'superadmin', { ...healthy, ...otherPages })
  for (const path of ['/', '/admin-users', '/changes', '/apps']) {
    await page.goto(path)
    await page.waitForTimeout(800)
    expect(await sidewaysScroll(page), path).toBeLessThanOrEqual(0)
    expect(await smallTargets(page), path).toEqual([])
  }
})

test('F30: nothing fades in or pulses, and the sidebar width does not animate', async ({ page }) => {
  await stubApi(page, 'superadmin', { ...healthy, ...otherPages })
  await page.goto('/')
  await page.waitForTimeout(800)
  const moving = await page.evaluate(() => [...document.querySelectorAll('*')].flatMap(el => {
    const s = getComputedStyle(el)
    const infinite = s.animationName !== 'none' && s.animationIterationCount === 'infinite' && !el.matches('.animate-spin, .animate-pulse, .topology-edge-live')
    const entrance = /hud-fade/.test(s.animationName)
    const width = (el.tagName === 'ASIDE' || el.tagName === 'MAIN') && parseFloat(s.transitionDuration) > 0 && /all|width|padding/.test(s.transitionProperty)
    return infinite || entrance || width ? [`${el.tagName}.${el.className}`] : []
  }))
  expect(moving).toEqual([])
})
