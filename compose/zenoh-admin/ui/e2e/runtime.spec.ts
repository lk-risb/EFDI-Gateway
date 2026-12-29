import { expect, test, type Page } from '@playwright/test'
import { fail, stubApi } from './stub'
import { healthy, runtimePage } from './fixtures'
import { lowContrast, setTheme, sidewaysScroll, smallTargets, unnamed } from './a11y'

const open = async (page: Page, overrides = {}, role: 'superadmin' | 'admin' = 'superadmin') => {
  const api = await stubApi(page, role, { ...healthy, ...runtimePage, ...overrides })
  const native: string[] = []
  page.on('dialog', d => { native.push(d.message()); void d.dismiss() })
  await page.goto('/runtime')
  return { ...api, native, sent: (key: string) => api.calls.filter(c => `${c.method} ${c.path}` === key) }
}
const integrations = (page: Page) => page.getByRole('tab', { name: 'Integrations' }).click()
const expand = async (page: Page) => { await integrations(page); await page.getByRole('button', { name: 'Expand all' }).click() }

test('services come first, integrations are the second tab', async ({ page }) => {
  await open(page)
  await expect(page.getByRole('tablist', { name: 'Runtime Control sections' }).getByRole('tab')).toHaveText(['Services', 'Integrations'])
  await expect(page.getByRole('button', { name: 'Stop tak_layer' })).toBeVisible()
  await expect(page.getByRole('button', { name: 'Save settings' })).toBeHidden()
  await integrations(page)
  await expect(page.getByRole('button', { name: 'Save settings' })).toBeVisible()
  await expect(page.getByRole('button', { name: 'Stop tak_layer' })).toBeHidden()
})

test('F3, F37: failed loads are errors, not "offline 0/0" or empty lists', async ({ page }) => {
  await open(page, Object.fromEntries(Object.keys(runtimePage).filter(k => k.startsWith('GET')).map(k => [k, fail()])))
  await expect(page.getByRole('button', { name: 'Retry' })).toHaveCount(1)   // services
  await expand(page)
  await expect(page.getByRole('button', { name: 'Retry' })).toHaveCount(4)   // settings, TAK servers, egress, NVG import
  for (const text of ['offline', '0/0', 'No TAK server rows.', 'No SitaWare server.', 'No NVG import.']) await expect(page.getByText(text, { exact: true })).toHaveCount(0)
  await expect(page.getByRole('button', { name: 'Save settings' })).toBeDisabled()
  for (const name of ['Add TAK server', 'Add SitaWare server', 'Add NVG import']) await expect(page.getByRole('button', { name })).toBeDisabled()
  await expect(page.locator('[data-sonner-toast]')).toHaveCount(1)
})

test('F37: empty lists say what they are', async ({ page }) => {
  await open(page, { 'GET /api/runtime/catalog': { services: [] }, 'GET /api/tak-servers': [], 'GET /api/sitaware-targets/egress': [], 'GET /api/sitaware-nvg-import': [] })
  await expect(page.getByText(/The control agent lists no service/)).toBeVisible()
  await expand(page)
  for (const text of ['No TAK server rows.', 'No SitaWare server.', 'No NVG import.']) await expect(page.getByText(text)).toBeVisible()
})

for (const [what, button, question, key] of [
  ['SitaWare server', 'Delete SitaWare server hq', /Delete SitaWare server "hq"/, 'DELETE /api/sitaware-targets/egress/e1'],
  ['NVG import', 'Delete NVG import partner', /Delete NVG import "partner"/, 'DELETE /api/sitaware-nvg-import/n1'],
] as const) {
  test(`deleting ${what} asks in the page and shows a refusal`, async ({ page }) => {
    const api = await open(page, { [key]: fail(400, 'The gateway said no') })
    await expand(page)
    await page.getByRole('button', { name: button }).click()
    await page.getByRole('dialog', { name: question }).getByRole('button', { name: 'Cancel' }).click()
    expect(api.sent(key)).toHaveLength(0)
    await page.getByRole('button', { name: button }).click()
    await page.getByRole('dialog').getByRole('button', { name: 'Delete' }).click()
    await expect(page.getByRole('dialog').getByRole('alert')).toHaveText('The gateway said no')
    expect(api.native).toEqual([])
  })
}

test('F7: the settings file import and the TAK certificate upload take the keyboard', async ({ page }) => {
  await open(page)
  await integrations(page)
  for (const name of ['Import', /upload its certificate/]) {
    const input = page.getByLabel(name)
    await input.focus()
    await expect(input).toBeFocused()
  }
})

test('F5, F8, F10, F24: services and integrations, all open, at 390 px', async ({ page }) => {
  await page.setViewportSize({ width: 390, height: 844 })
  for (const theme of ['light', 'dark'] as const) {
    await setTheme(page, theme)
    await open(page)
    // The name must not be squeezed away by the state and the buttons.
    expect((await page.getByRole('paragraph').filter({ hasText: /^tak_layer$/ }).boundingBox())!.width).toBeGreaterThan(50)
    await page.getByRole('button', { name: 'Show logs of tak_layer' }).click()
    for (const check of [unnamed, smallTargets]) expect(await check(page)).toEqual([])
    expect(await sidewaysScroll(page)).toBeLessThanOrEqual(0)
    expect(await lowContrast(page), theme).toEqual([])
    await expand(page)
    await page.getByRole('button', { name: 'Add TAK server' }).click()
    await page.getByRole('button', { name: 'Add NVG import' }).click()
    await expect(page.getByLabel('Export address').last()).toBeVisible()
    expect(await unnamed(page)).toEqual([])
    expect(await smallTargets(page)).toEqual([])
    expect(await sidewaysScroll(page)).toBeLessThanOrEqual(0)
    expect(await lowContrast(page), theme).toEqual([])
    const narrow = await page.locator('main input[type=text], main input:not([type])').evaluateAll(els => els.filter(e => e.checkVisibility() && e.getBoundingClientRect().width < 60).map(e => e.outerHTML.slice(0, 80)))
    expect(narrow).toEqual([])
  }
})

test('a saved new TAK server is one row', async ({ page }) => {
  const rows: unknown[] = []
  const saved = { name: 'south', host: 'tak2.example.org', port: 8089, enabled: true, tls: true, alerts: true, receive: false, has_certificate: false }
  await open(page, { 'GET /api/tak-servers': rows, 'POST /api/tak-servers': () => { rows.push(saved); return saved } })
  await expand(page)
  await page.getByRole('button', { name: 'Add TAK server' }).click()
  const address = page.getByLabel('Address', { exact: true })
  const row = address.locator('..')
  await row.getByLabel('Name', { exact: true }).fill('south')
  await address.fill('tak2.example.org')
  await row.getByRole('button', { name: /Save/ }).click()
  await expect(page.getByTitle('not yet saved')).toHaveCount(0)
  await expect(address).toHaveCount(1)
})

test('chosen TAK files survive closing the group, and can be cleared', async ({ page }) => {
  const api = await open(page, { 'POST /api/integrations/tak': {} })
  await expand(page)
  await page.getByLabel('CA root').setInputFiles({ name: 'ca-root.pem', mimeType: 'text/plain', buffer: Buffer.from('x') })
  await page.getByRole('button', { name: 'Collapse all' }).click()
  await page.getByRole('button', { name: 'Expand all' }).click()
  await expect(page.getByText('ca-root.pem')).toBeVisible()
  await page.getByRole('button', { name: 'Upload TAK package' }).click()
  await expect.poll(() => api.sent('POST /api/integrations/tak').length).toBe(1)
  await expect(page.getByText('ca-root.pem')).toHaveCount(0)
  await page.getByLabel('CA root').setInputFiles({ name: 'ca-root.pem', mimeType: 'text/plain', buffer: Buffer.from('x') })
  await page.getByRole('button', { name: 'Clear chosen files' }).click()
  await expect(page.getByText('ca-root.pem')).toHaveCount(0)
  await expect(page.getByRole('button', { name: 'Upload TAK package' })).toBeDisabled()
})

test('Save settings sends only what was changed, so an old page does not write its other values back', async ({ page }) => {
  const api = await open(page)
  await integrations(page)
  await page.locator('input[name="EXTRA_SETTING"]').fill('2')
  await page.getByRole('button', { name: 'Save settings' }).click()
  await expect.poll(() => api.sent('PUT /api/runtime/config').map(c => c.body)).toEqual([{ values: { EXTRA_SETTING: '2' } }])
})
