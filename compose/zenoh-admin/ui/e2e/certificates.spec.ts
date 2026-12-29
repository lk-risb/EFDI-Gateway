import { expect, test } from '@playwright/test'
import { fail, stubApi } from './stub'
import { certPage, fleetPage, otherPages } from './fixtures'
import { lowContrast, setTheme, sidewaysScroll, smallTargets, unnamed } from './a11y'

test('F3: failed loads are errors, not "unavailable" pills or loading for ever', async ({ page }) => {
  await stubApi(page, 'superadmin', Object.fromEntries(Object.keys(certPage).map(k => [k, fail()])))
  await page.goto('/certificates')
  const tab = (name: string) => page.getByRole('tablist', { name: 'Certificate sections' }).getByRole('tab', { name }).click()
  // Secured state above the tabs, then: issuer and local certificates; enrollment activity.
  await expect(page.getByRole('button', { name: 'Retry' })).toHaveCount(3)
  await tab('Enrollment')
  await expect(page.getByRole('button', { name: 'Retry' })).toHaveCount(2)
  for (const text of [/unavailable$/, /Loading invitations/, 'No router invitations created.', /signing disabled/, /local identities/]) await expect(page.getByText(text)).toHaveCount(0)
  await expect(page.getByRole('button', { name: 'Create invitation' })).toBeDisabled()
  await expect(page.locator('[data-sonner-toast]')).toHaveCount(1)
})

test('F1: identity cannot be applied while the current names did not load', async ({ page }) => {
  await stubApi(page, 'superadmin', { ...certPage, 'GET /api/config': fail() })
  await page.goto('/certificates')
  await page.getByRole('tab', { name: 'Replace certificates' }).click()
  await expect(page.getByRole('button', { name: 'Upload and switch to mTLS' })).toBeDisabled()
  await expect(page.getByRole('button', { name: /Request certificate from the CA/ })).toBeDisabled()
  await expect(page.getByRole('button', { name: 'Retry' })).toBeVisible()
})

test('F25: each "unavailable" state says the next step', async ({ page }) => {
  await stubApi(page, 'superadmin', certPage)
  await page.goto('/certificates')
  await page.getByRole('tab', { name: 'Status' }).click()
  await expect(page.getByText(/cannot create invitations/)).toBeVisible()
  await expect(page.locator('main').getByRole('link', { name: 'Gateways' })).toBeVisible()
  await expect(page.getByText(/Signed policy is off/)).toBeVisible()
  await expect(page.getByText(/does not renew by itself/)).toBeVisible()
})

test('F5, F8, F10, F24: certificates with everything filled, at 390 px', async ({ page }) => {
  await page.setViewportSize({ width: 390, height: 844 })
  for (const theme of ['light', 'dark'] as const) {
    await setTheme(page, theme)
    await stubApi(page, 'superadmin', { ...certPage, 'GET /api/certs/bootstrap/status': { bootstrap: false } })
    await page.goto('/certificates')
    for (const [name, shows] of [['Status', 'Local trust material'], ['Replace certificates', 'matches the certificate'], ['Enrollment', 'Branch router']]) {
      await page.getByRole('tab', { name }).click()
      await expect(page.getByText(shows).first()).toBeVisible()
      expect(await unnamed(page), name).toEqual([])
      expect(await smallTargets(page), name).toEqual([])
      expect(await sidewaysScroll(page), name).toBeLessThanOrEqual(0)
      expect(await lowContrast(page), `${theme} ${name}`).toEqual([])
    }
  }
})

test('status is first, replacing and enrolling are behind their tabs', async ({ page }) => {
  await stubApi(page, 'superadmin', { ...certPage, 'GET /api/certs/bootstrap/status': { bootstrap: false } })
  await page.goto('/certificates')
  await expect(page.getByRole('tablist', { name: 'Certificate sections' }).getByRole('tab')).toHaveText(['Status', 'Replace certificates', 'Enrollment'])
  await expect(page.getByRole('heading', { name: 'Local trust material' })).toBeVisible()
  await expect(page.getByRole('button', { name: /^Upload and/ })).toBeHidden()
  await page.getByRole('tab', { name: 'Replace certificates' }).click()
  await expect(page.getByRole('button', { name: 'Upload and rotate identity' })).toBeVisible()
  await page.getByRole('tab', { name: 'Enrollment' }).click()
  await expect(page.getByRole('button', { name: 'Create invitation' })).toBeVisible()
})

test('a router that is not secured yet opens on the replace tab', async ({ page }) => {
  await stubApi(page, 'superadmin', { ...certPage, 'GET /api/certs/bootstrap/status': { bootstrap: true } })
  await page.goto('/certificates')
  await expect(page.getByRole('button', { name: 'Upload and switch to mTLS' })).toBeVisible()
})

test('after a rotation the file fields are empty again', async ({ page }) => {
  await stubApi(page, 'superadmin', { ...certPage, 'GET /api/certs/bootstrap/status': { bootstrap: false }, 'POST /api/certs/bootstrap': {}, 'POST /api/certs/inspect': { common_name: null } })
  await page.goto('/certificates')
  await page.getByRole('tab', { name: 'Replace certificates' }).click()
  const files = [page.getByLabel(/^CA root \(/), page.getByLabel(/^Certificate \(/), page.getByLabel(/^Private key \(/)]
  for (const input of files) await input.setInputFiles({ name: 'new.pem', mimeType: 'application/x-pem-file', buffer: Buffer.from('pem') })
  await page.getByRole('button', { name: 'Upload and rotate identity' }).click()
  for (const input of files) await expect(input).toHaveValue('')
})

test('replacing has two separate ways with plain words', async ({ page }) => {
  await stubApi(page, 'superadmin', certPage)
  await page.goto('/certificates')
  for (const name of ['Names on the certificate', 'Upload certificate files', 'Ask the certificate authority']) await expect(page.getByRole('heading', { name })).toBeVisible()
  await expect(page.getByLabel('Name of this gateway')).toHaveValue('gateway1')
  await expect(page.getByLabel('Organisation path')).toHaveValue('xx/org/unit')
})

test('the Gateways link opens the tab that holds the token form', async ({ page }) => {
  await stubApi(page, 'superadmin', { ...otherPages, ...fleetPage, ...certPage })
  await page.goto('/certificates')
  await page.getByRole('tab', { name: 'Status' }).click()
  await page.locator('main').getByRole('link', { name: 'Gateways' }).click()
  await expect(page.getByRole('tab', { name: 'Maintenance' })).toHaveAttribute('aria-selected', 'true')
  await expect(page.getByRole('button', { name: /token/i }).first()).toBeVisible()
})
