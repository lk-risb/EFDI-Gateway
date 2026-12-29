import { expect, test, type Page } from '@playwright/test'
import { fail, stubApi } from './stub'
import { healthy, otherPages } from './fixtures'
import { lowContrast, setTheme, sidewaysScroll, smallTargets, unnamed } from './a11y'

const signedOut = { 'POST /auth/refresh': fail(401, 'No refresh token'), 'GET /auth/oidc/config': { enabled: true, provider_name: 'SSO' } }
const alert = (page: Page) => page.getByRole('main').or(page.locator('form, body')).first().getByRole('alert')
const toasts = (page: Page) => page.locator('[data-sonner-toast]')

for (const [code, text] of [['oidc', /sign-in was not completed/i], ['disabled', /account is disabled/i], ['provider', /sign-in server cannot be reached/i], ['<b>x</b>', /^Sign-in failed/]] as const) {
  test(`F21: /login?error=${code} is one inline message`, async ({ page }) => {
    await stubApi(page, 'superadmin', signedOut)
    await page.goto(`/login?error=${encodeURIComponent(code)}`)
    await expect(alert(page)).toHaveText(text)
    await expect(toasts(page)).toHaveCount(0)
  })
}

test('F21, F15: a refused password is said under the form, not in a toast', async ({ page }) => {
  const api = await stubApi(page, 'superadmin', { ...signedOut, 'POST /auth/login': fail(401, 'Invalid credentials. After 5 wrong passwords, wait 15 minutes.') })
  await page.goto('/login')
  await expect(page.getByRole('alert')).toHaveCount(0)
  await page.getByLabel('Username').fill('a')
  await page.getByLabel('Password', { exact: true }).fill('b')
  await page.getByRole('button', { name: 'Sign in', exact: true }).click()
  await expect(alert(page)).toHaveText('Invalid credentials. After 5 wrong passwords, wait 15 minutes.')
  await expect(toasts(page)).toHaveCount(0)
  api.answers['POST /auth/login'] = () => ({ status: 429, body: { detail: 'too many requests' } })
  await page.getByRole('button', { name: 'Sign in', exact: true }).click()
  await expect(alert(page)).toHaveText('Too many requests from this address. Wait a minute, then try again.')
})

for (const [detail, text] of [['Session expired. Sign in again.', 'Session expired. Sign in again.'], ['Single sign-on ended this session', 'Single sign-on ended this session. Sign in again.']]) {
  test(`F19: "${detail}" is said once on the sign-in page`, async ({ page }) => {
    const api = await stubApi(page, 'superadmin', { ...healthy, ...otherPages })
    await page.goto('/admin-users')
    await expect(page.getByRole('heading', { name: 'Admin Users' })).toBeVisible()
    api.answers['POST /auth/refresh'] = fail(401, detail)
    api.answers['GET /api/audit-log'] = fail(401, 'Not authenticated')
    await page.getByRole('link', { name: 'Audit Logs' }).click()
    await expect(page).toHaveURL(/\/login$/)
    await expect(page.getByText(text)).toHaveCount(1)
    api.answers['POST /auth/refresh'] = fail(401, 'No refresh token')   // the stored reason is used up
    await page.reload()
    await expect(page.getByRole('button', { name: 'Sign in', exact: true })).toBeVisible()
    await expect(page.getByText(text)).toHaveCount(0)
  })
}

test('F10, F24, F5: the sign-in page with a message, at 390 px in both themes', async ({ page }) => {
  await page.setViewportSize({ width: 390, height: 844 })
  await stubApi(page, 'superadmin', signedOut)
  for (const theme of ['light', 'dark'] as const) {
    await setTheme(page, theme)
    await page.goto('/login?error=oidc')
    await expect(page.getByRole('link', { name: 'Sign in with SSO' })).toBeVisible()
    expect(await lowContrast(page), theme).toEqual([])
    expect(await smallTargets(page)).toEqual([])
  }
})

test('F21: a wrong shell password is said at the field', async ({ page }) => {
  await stubApi(page, 'superadmin', { 'POST /auth/shell-elevate': fail(400, 'Invalid password. After 5 wrong passwords, wait 15 minutes.') })
  await page.goto('/shell')
  const field = page.getByLabel('Your admin password', { exact: true })
  await field.fill('x')
  await page.getByRole('button', { name: 'Unlock shell' }).click()
  await expect(field).toHaveAttribute('aria-invalid', 'true')
  await expect(field).toHaveAccessibleDescription(/Invalid password/)
  await expect(toasts(page)).toHaveCount(0)
})

test('F12: the Shell heading sits under the header and follows the collapsed sidebar', async ({ page }) => {
  await page.setViewportSize({ width: 1280, height: 800 })
  await stubApi(page, 'superadmin', {})
  await page.goto('/shell')
  const heading = page.getByRole('heading', { name: 'Shell', level: 1 })
  const header = (await page.getByRole('banner').boundingBox())!
  const nav = page.getByRole('navigation').first()
  const left = async () => (await heading.boundingBox())!.x
  expect((await heading.boundingBox())!.y).toBeGreaterThanOrEqual(header.y + header.height)
  const open = await left()
  expect(open).toBeGreaterThanOrEqual(240)
  await page.getByRole('button', { name: 'Collapse navigation' }).click()
  await page.mouse.move(900, 500)
  await expect.poll(left).toBeLessThan(open - 150)
  expect(await left()).toBeGreaterThanOrEqual(64)
  expect(await nav.count()).toBeGreaterThan(0)
})

test('F8, F10, F24: the locked shell at 390 px', async ({ page }) => {
  await page.setViewportSize({ width: 390, height: 844 })
  await stubApi(page, 'superadmin', {})
  for (const theme of ['light', 'dark'] as const) {
    await setTheme(page, theme)
    await page.goto('/shell')
    await expect(page.getByRole('button', { name: 'Unlock shell' })).toBeVisible()
    expect(await lowContrast(page), theme).toEqual([])
    expect(await smallTargets(page)).toEqual([])
    expect(await sidewaysScroll(page)).toBeLessThanOrEqual(0)
    expect(await unnamed(page)).toEqual([])
  }
})

for (const [button, field, path, detail] of [
  ['Change password', 'Current password', 'POST /api/admin-users/me/change-password', 'Current password is incorrect. After 5 wrong passwords, wait 15 minutes.'],
  ['Change username', 'Password, to confirm the new name', 'POST /api/admin-users/me/change-username', 'Current password is incorrect. After 5 wrong passwords, wait 15 minutes.'],
]) {
  test(`F21: a wrong password in "${button}" is said at its field`, async ({ page }) => {
    await stubApi(page, 'superadmin', { ...healthy, [path]: fail(400, detail) })
    await page.goto('/')
    await page.getByRole('button', { name: 'User menu' }).click()
    await page.getByRole('button', { name: /Profile settings|User settings|Change password/ }).first().click()
    const dialog = page.getByRole('dialog')
    const input = dialog.getByLabel(field, { exact: true })
    await input.fill('wrong-password')
    if (button === 'Change password') {
      await dialog.getByLabel('New password (12 characters or more)', { exact: true }).fill('Longer-Password-1')
      await dialog.getByLabel('Confirm new password', { exact: true }).fill('Longer-Password-1')
    }
    await dialog.getByRole('button', { name: button }).click()
    await expect(input).toHaveAttribute('aria-invalid', 'true')
    await expect(input).toHaveAccessibleDescription(/incorrect/)
  })
}
