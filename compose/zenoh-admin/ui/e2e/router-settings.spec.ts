import { expect, test, type Page } from '@playwright/test'
import { stubApi, fail, type Call } from './stub'
import { CONFIG_FIELDS, configPage } from './fixtures'
import { lowContrast, setTheme, sidewaysScroll, smallTargets } from './a11y'

// The Access label also carries the count of exceptions to fix.
const tab = (page: Page, name: string) => page.getByRole('tab', { name: new RegExp(`^${name}( \\(.*\\))?$`) })
const cutButton = (page: Page) => page.getByRole('button', { name: 'Cut a router…' })
const cutDialog = (page: Page) => page.getByRole('dialog', { name: 'Cut a partner or edge router now' })
async function fillCut(page: Page) {
  await cutButton(page).click()
  const cut = cutDialog(page)
  await cut.getByLabel('Certificate name').fill('peer-xx')
  await cut.getByLabel(/^Why/).fill('left the exercise')
  await cut.getByLabel(/^Type CUT/).fill('CUT peer-xx')
  await cut.getByRole('button', { name: 'Cut now' }).click()
}
const bar = (page: Page) => page.getByRole('region', { name: 'Save changes' })
const save = (page: Page) => bar(page).getByRole('button', { name: 'Save and restart' })
const writes = (calls: Call[]) => calls.filter(c => c.method === 'PUT' || c.path === '/api/config/validate')

test('the old address /config opens Router settings', async ({ page }) => {
  await stubApi(page, 'superadmin', configPage)
  await page.goto('/config')
  await expect(page).toHaveURL(/\/router-settings$/)
  await expect(page.getByRole('heading', { level: 1 })).toHaveText('Router settings')
})

test('the tabs come directly below the title and the cut button is one click from every tab', async ({ page }) => {
  await stubApi(page, 'superadmin', configPage)
  await page.goto('/router-settings')
  await expect(save(page)).toBeEnabled()
  const title = (await page.getByRole('heading', { level: 1 }).boundingBox())!
  const tabs = (await page.getByRole('tablist', { name: 'Router settings sections' }).boundingBox())!
  expect(tabs.y - (title.y + title.height)).toBeLessThan(48)
  for (const name of ['Network', 'Access', 'Release rules', 'Radar sites', 'Advanced']) {
    await tab(page, name).click()
    await cutButton(page).click()
    await expect(cutDialog(page)).toBeVisible()
    await page.keyboard.press('Escape')
    await expect(cutDialog(page)).toHaveCount(0)
  }
})

test('Why blocked and Exceptions are in Access below the lists, and the tab says how many need a reason', async ({ page }) => {
  await stubApi(page, 'superadmin', configPage)
  await page.goto('/router-settings')
  await expect(page.getByRole('tab', { name: 'Access (1 to fix)' })).toBeVisible()
  await expect(page.getByRole('heading', { name: /Why is this key/ })).toBeHidden()
  await tab(page, 'Access').click()
  const lists = (await page.getByRole('textbox', { name: 'Gateway peers' }).boundingBox())!.y
  for (const name of [/Why is this key allowed or blocked/, /Exceptions/]) {
    expect((await page.getByRole('heading', { name }).boundingBox())!.y).toBeGreaterThan(lists)
  }
  await expect(page.getByText('no reason recorded')).toBeVisible()
})

test('a cut is possible when the config did not load, and a refused cut says so in the dialog', async ({ page }) => {
  const api = await stubApi(page, 'superadmin', { ...configPage, 'GET /api/config': fail(500, 'Could not parse current config'), 'POST /api/config/cut': fail(422, 'no such partner') })
  await page.goto('/router-settings')
  await fillCut(page)
  await expect(cutDialog(page).getByRole('alert')).toContainText('no such partner')
  expect(api.calls.filter(c => c.path === '/api/config/cut')).toHaveLength(1)
})

test('the switch sits next to its label, at the left', async ({ page }) => {
  await page.setViewportSize({ width: 1440, height: 900 })
  await stubApi(page, 'superadmin', configPage)
  await page.goto('/router-settings')
  const toggle = (await page.getByRole('switch', { name: 'Verify name on connect' }).boundingBox())!
  const label = (await page.getByText('Verify name on connect', { exact: true }).boundingBox())!
  expect(label.x - (toggle.x + toggle.width)).toBeGreaterThanOrEqual(0)
  expect(label.x - (toggle.x + toggle.width)).toBeLessThanOrEqual(16)
})

test('one Save sends edits from two tabs and every untouched list, after the change summary is confirmed', async ({ page }) => {
  const api = await stubApi(page, 'superadmin', configPage)
  await page.goto('/router-settings')
  await tab(page, 'Network').click()
  await page.getByLabel('Local mTLS port').fill('7500')
  await tab(page, 'Access').click()
  const edges = page.getByRole('textbox', { name: 'Edge routers' })
  await edges.press('Control+End')
  await edges.pressSequentially('\nxx/org/unit/site-c-edge')
  await tab(page, 'Network').click()
  await expect(page.getByLabel('Local mTLS port')).toHaveValue('7500')

  await save(page).click()
  const dialog = page.getByRole('dialog', { name: 'Save and restart the router?' })
  await expect(dialog).toContainText('edge router site-c-edge may send data')
  await expect(dialog).toContainText('Local mTLS port: 7447 to 7500')
  await expect(dialog).toContainText('Partner peer-xx has no reason recorded.')
  await expect(dialog).toContainText('stops 3 keys')
  expect(api.calls.filter(c => c.method === 'PUT')).toHaveLength(0)

  await dialog.getByRole('button', { name: 'Save and restart' }).click()
  await expect.poll(() => api.calls.filter(c => c.method === 'PUT').length).toBe(1)
  expect(api.calls.find(c => c.method === 'PUT')!.body).toEqual({
    ...CONFIG_FIELDS, mtls_port: 7500, edge_routers: [...CONFIG_FIELDS.edge_routers, 'xx/org/unit/site-c-edge'],
  })
})

test('after a failed load Save is disabled and nothing can be sent', async ({ page }) => {
  const api = await stubApi(page, 'superadmin', { ...configPage, 'GET /api/config': fail(500, 'Could not parse current config') })
  await page.goto('/router-settings')
  await expect(page.getByText('Could not parse current config').first()).toBeVisible()
  await expect(page.getByRole('button', { name: 'Retry' })).toBeVisible()
  await expect(save(page)).toBeDisabled()
  await expect(bar(page).getByRole('button', { name: 'Validate' })).toBeDisabled()
  await expect(page.getByLabel('Local mTLS port')).toHaveCount(0)
  await page.keyboard.press('Control+Enter')
  expect(writes(api.calls)).toEqual([])
  api.answers['GET /api/config'] = configPage['GET /api/config']
  await page.getByRole('button', { name: 'Retry' }).click()
  await expect(save(page)).toBeEnabled()
})

test('a refused validation saves nothing', async ({ page }) => {
  const api = await stubApi(page, 'superadmin', { ...configPage, 'POST /api/config/validate': fail(422, 'edge_routers: each root must end in -edge') })
  await page.goto('/router-settings')
  await save(page).click()
  await expect(page.locator('[data-sonner-toast]', { hasText: 'must end in -edge' })).toBeVisible()
  await expect(page.getByRole('dialog')).toHaveCount(0)
  expect(api.calls.filter(c => c.method === 'PUT')).toHaveLength(0)
})

test('a cut name does not come back with the next Save', async ({ page }) => {
  const api = await stubApi(page, 'superadmin', { ...configPage, 'POST /api/config/cut': { cut: 'peer-xx', register_revoked: false, apply: { status: 'applied' } } })
  await page.goto('/router-settings')
  await fillCut(page)
  await expect(cutDialog(page)).toHaveCount(0)
  await save(page).click()
  await page.getByRole('dialog').getByRole('button', { name: 'Save and restart' }).click()
  await expect.poll(() => api.calls.filter(c => c.method === 'PUT').length).toBe(1)
  expect((api.calls.find(c => c.method === 'PUT')!.body as typeof CONFIG_FIELDS).partners).toEqual([])
})

test('release rules that did not load cannot be overwritten', async ({ page }) => {
  const api = await stubApi(page, 'superadmin', { ...configPage, 'GET /api/release-rules': fail(500, 'cannot read rules.json') })
  await page.goto('/router-settings')
  await tab(page, 'Release rules').click()
  const panel = page.getByRole('tabpanel', { name: 'Release rules' })
  await expect(panel.getByRole('button', { name: 'Retry' })).toBeVisible()
  await expect(panel.getByRole('button', { name: /^Add/ })).toHaveCount(0)
  expect(api.calls.filter(c => c.method === 'PUT')).toHaveLength(0)
})

test('F8: every control on every tab has a name', async ({ page }) => {
  await stubApi(page, 'superadmin', configPage)
  await page.goto('/router-settings')
  await expect(save(page)).toBeEnabled()
  const unnamed = await page.locator('main input:not([type=hidden]), main select, main textarea, main [role=switch]').evaluateAll(els =>
    els.filter(el => !(el as HTMLInputElement).labels?.length && !el.getAttribute('aria-label') && !el.getAttribute('aria-labelledby')).map(el => el.outerHTML.slice(0, 120)))
  expect(unnamed).toEqual([])
})

for (const theme of ['light', 'dark'] as const) {
  test(`every tab: contrast, targets and no sideways scroll at 390 px, ${theme}`, async ({ page }) => {
    await setTheme(page, theme)
    await page.setViewportSize({ width: 390, height: 844 })
    await stubApi(page, 'superadmin', configPage)
    await page.goto('/router-settings')
    await expect(save(page)).toBeEnabled()
    for (const name of ['Network', 'Access', 'Release rules', 'Radar sites', 'Advanced']) {
      await tab(page, name).click()
      expect(await sidewaysScroll(page), name).toBeLessThanOrEqual(0)
      expect(await smallTargets(page), name).toEqual([])
      expect(await lowContrast(page), name).toEqual([])
    }
    await cutButton(page).click()
    expect(await sidewaysScroll(page), 'cut dialog').toBeLessThanOrEqual(0)
    expect((await cutDialog(page).boundingBox())!.width, 'cut dialog').toBeLessThanOrEqual(390)
  })
}

test('leaving with unsaved edits asks before Reload throws them away', async ({ page }) => {
  await stubApi(page, 'superadmin', configPage)
  await page.goto('/router-settings')
  await tab(page, 'Network').click()
  await page.getByLabel('Local mTLS port').fill('7500')
  await bar(page).getByRole('button', { name: 'Reload' }).click()
  await page.getByRole('dialog', { name: 'Discard your changes?' }).getByRole('button', { name: 'Cancel' }).click()
  await expect(page.getByLabel('Local mTLS port')).toHaveValue('7500')
})

test('a reader of the role admin sees the settings and no Save', async ({ page }) => {
  await stubApi(page, 'admin', configPage)
  await page.goto('/router-settings')
  await tab(page, 'Network').click()
  await expect(page.getByLabel('Local mTLS port')).toBeDisabled()
  await expect(save(page)).toHaveCount(0)
  await expect(cutButton(page)).toHaveCount(0)
})

const STALE = 'Someone changed these settings after this page loaded them. Nothing was saved. Reload, then make your change again.'
const sentVersions = (calls: Call[]) => calls.filter(c => c.method === 'PUT').map(c => c.headers['x-loaded-version'])
async function saveForm(page: Page) {
  await save(page).click()
  await page.getByRole('dialog', { name: 'Save and restart the router?' }).getByRole('button', { name: 'Save and restart' }).click()
}

test('a save after someone else\'s change says so and keeps what was typed, unsaved', async ({ page }) => {
  const api = await stubApi(page, 'superadmin', { ...configPage, 'PUT /api/config': fail(409, STALE) })
  await page.goto('/router-settings')
  await tab(page, 'Network').click()
  await page.getByLabel('Local mTLS port').fill('7500')
  await saveForm(page)
  const dialog = page.getByRole('dialog')
  await expect(dialog.getByRole('alert')).toHaveText(STALE)
  expect(sentVersions(api.calls)).toEqual(['v1'])
  await dialog.getByRole('button', { name: 'Cancel' }).click()
  await expect(page.getByLabel('Local mTLS port')).toHaveValue('7500')
  await expect(bar(page)).toContainText('You have unsaved changes')
})

for (const [what, replaced, sends] of [['only the cut changed the config', 'v1', 'v3'], ['something else changed it too', 'v9', 'v1']]) {
  test(`after a cut, when ${what}, the form saves with version ${sends}`, async ({ page }) => {
    const answer = { cut: 'peer-xx', register_revoked: false, apply: { status: 'applied', replaced_version: replaced, loaded_version: 'v3' } }
    const api = await stubApi(page, 'superadmin', { ...configPage, 'POST /api/config/cut': answer })
    await page.goto('/router-settings')
    await expect(save(page)).toBeEnabled()
    await fillCut(page)
    await expect(cutDialog(page)).toHaveCount(0)
    await saveForm(page)
    await expect.poll(() => sentVersions(api.calls)).toEqual([sends])
  })
}

const rawText = (page: Page) => page.getByRole('textbox', { name: 'Router config text' })
const rawSave = (page: Page) => page.getByRole('button', { name: 'Save this text' })
const rawReads = (calls: Call[]) => calls.filter(c => c.method === 'GET' && c.path === '/api/config/rendered').length
const openRaw = async (page: Page, role: 'superadmin' | 'admin' = 'superadmin', overrides = {}) => {
  const api = await stubApi(page, role, { ...configPage, ...overrides })
  await page.goto('/router-settings')
  await tab(page, 'Advanced').click()
  return api
}

test('the raw config is edited and saved in Advanced, after a question', async ({ page }) => {
  const api = await openRaw(page)
  await expect(rawText(page)).toHaveValue(/connect/)
  await page.getByRole('textbox', { name: 'Endpoint to add' }).fill('tls/router-b.example.org:7447')
  await page.getByRole('button', { name: 'Add to connect.endpoints' }).click()
  await rawSave(page).click()
  expect(api.calls.filter(c => c.method === 'PUT')).toHaveLength(0)
  const configReads = api.calls.filter(c => c.path === '/api/config' && c.method === 'GET').length
  await page.getByRole('dialog', { name: 'Save this text and restart the router?' }).getByRole('button', { name: 'Save and restart' }).click()
  await expect.poll(() => api.calls.filter(c => c.method === 'PUT' && c.path === '/api/config/rendered').length).toBe(1)
  expect(JSON.stringify(api.calls.find(c => c.method === 'PUT')!.body)).toContain('router-b.example.org')
  await expect.poll(() => api.calls.filter(c => c.path === '/api/config' && c.method === 'GET').length).toBeGreaterThan(configReads)
})

test('F3: a raw config that did not load cannot be saved over, also when the form did not load', async ({ page }) => {
  const api = await openRaw(page, 'superadmin', { 'GET /api/config': fail(500, 'Could not parse current config'), 'GET /api/config/rendered': fail() })
  await expect(rawSave(page)).toBeDisabled()
  api.answers['GET /api/config/rendered'] = configPage['GET /api/config/rendered']
  await page.getByRole('tabpanel').getByRole('alert').filter({ hasText: 'host control agent' }).getByRole('button', { name: 'Retry' }).click()
  await expect(rawText(page)).toHaveValue(/connect/)
  await expect(rawSave(page)).toBeEnabled()
})

test('unsaved form changes block the raw save', async ({ page }) => {
  await openRaw(page)
  await expect(rawText(page)).toHaveValue(/connect/)
  await page.getByRole('switch', { name: 'Storage plugin loading' }).click()
  await expect(rawSave(page)).toBeDisabled()
  await expect(page.getByText('Save or reload the form first')).toBeVisible()
})

test('an edited raw text blocks the form save, and Reload asks first', async ({ page }) => {
  await openRaw(page)
  await rawText(page).fill('{ mode: "router" }')
  await expect(save(page)).toBeDisabled()
  await expect(bar(page)).toContainText('raw config text')
  await bar(page).getByRole('button', { name: 'Reload' }).click()
  await page.getByRole('dialog', { name: 'Discard your changes?' }).getByRole('button', { name: 'Discard' }).click()
  await expect(rawText(page)).toHaveValue(/connect/)
  await expect(save(page)).toBeEnabled()
})

test('a cut reads the raw config again, so an old text cannot undo it', async ({ page }) => {
  const api = await openRaw(page, 'superadmin', { 'POST /api/config/cut': { cut: 'peer-xx', register_revoked: false, apply: { status: 'applied' } } })
  await expect(rawText(page)).toHaveValue(/connect/)
  api.answers['GET /api/config/rendered'] = { rendered: '{ after: "cut" }' }
  await fillCut(page)
  await expect(rawText(page)).toHaveValue(/cut/)
})

test('the router that is this host stays editable when the topology lists it', async ({ page }) => {
  const node = { namespace: CONFIG_FIELDS.partner_namespace, config_fields: CONFIG_FIELDS, role: 'hq', online: true, healthy: true, last_seen_seconds: 1 }
  await openRaw(page, 'superadmin', { 'GET /api/topology': { nodes: [node], transport_edges: [] } })
  await expect(page.getByRole('combobox', { name: 'Router', exact: true })).toHaveValue('local')
  await expect(rawText(page)).toBeEditable()
  await expect(page.getByRole('combobox', { name: 'Router', exact: true }).locator('option')).toHaveCount(1)
})

test('with a config the form cannot read, Reload and a raw save still read the text again', async ({ page }) => {
  const api = await openRaw(page, 'superadmin', { 'GET /api/config': fail(500, 'Could not parse current config') })
  await rawText(page).fill('{ mode: "router" }')
  await bar(page).getByRole('button', { name: 'Reload' }).click()
  await page.getByRole('dialog', { name: 'Discard your changes?' }).getByRole('button', { name: 'Discard' }).click()
  await expect(rawText(page)).toHaveValue(/connect/)
  await rawText(page).fill('{ mode: "client" }')
  const before = rawReads(api.calls)
  await rawSave(page).click()
  await page.getByRole('dialog').getByRole('button', { name: 'Save and restart' }).click()
  await expect.poll(() => rawReads(api.calls)).toBeGreaterThan(before)
  await expect(bar(page)).not.toContainText('raw config text')
})

test('the router process has its state and Start', async ({ page }) => {
  const api = await openRaw(page)
  await expect(page.getByText('Control agent: 127.0.0.1:8790')).toBeVisible()
  await page.getByRole('button', { name: 'Start zenoh' }).click()
  await expect.poll(() => api.calls.filter(c => c.path === '/api/runtime/services/zenoh/start').length).toBe(1)
})

test('an admin gets no raw editor and asks for none', async ({ page }) => {
  const api = await openRaw(page, 'admin')
  await expect(page.getByRole('heading', { name: 'Router plugins' })).toBeVisible()
  await expect(rawText(page)).toHaveCount(0)
  expect(rawReads(api.calls)).toBe(0)
})

test('a file loaded in Advanced replaces the raw text, also when the form cannot read it', async ({ page }) => {
  const api = await openRaw(page)
  await expect(rawText(page)).toHaveValue(/connect/)
  api.answers['GET /api/config'] = fail(500, 'Could not parse current config')
  api.answers['GET /api/config/rendered'] = { rendered: '{ loaded: "file" }' }
  await page.getByLabel('Config file').setInputFiles({ name: 'x.json5', mimeType: 'text/plain', buffer: Buffer.from('{ loaded: "file" }') })
  await page.getByRole('dialog', { name: 'Load x.json5?' }).getByRole('button', { name: 'Load and restart' }).click()
  await expect(rawText(page)).toHaveValue(/loaded/)
})

test('an unsaved raw text blocks Cut, says why, and locks the form', async ({ page }) => {
  await openRaw(page)
  await rawText(page).fill('{ mode: "router" }')
  await expect(cutButton(page)).toBeDisabled()
  await expect(cutButton(page)).toHaveAccessibleDescription(/raw config text/)
  await expect(page.getByText('Save or discard the raw config text first')).toBeVisible()
  await expect(page.getByRole('switch', { name: 'Storage plugin loading' })).toBeDisabled()
  await expect(page.getByLabel('Config file')).toBeDisabled()
  await expect(page.getByRole('combobox', { name: 'Router', exact: true })).toBeDisabled()
  await tab(page, 'Network').click()
  await expect(page.getByLabel('Local mTLS port')).toBeDisabled()
  await tab(page, 'Access').click()
  await expect(page.getByRole('textbox', { name: 'Gateway peers' })).toBeDisabled()
})

test('unsaved form changes make the raw text read-only', async ({ page }) => {
  await openRaw(page)
  await expect(rawText(page)).toHaveValue(/connect/)
  await page.getByRole('switch', { name: 'Storage plugin loading' }).click()
  await expect(rawText(page)).not.toBeEditable()
  await expect(page.getByRole('textbox', { name: 'Endpoint to add' })).toBeDisabled()
  for (const name of ['Add to connect.endpoints', 'Open a file in the editor']) await expect(page.getByRole('button', { name })).toBeDisabled()
})

test('Discard reads the saved settings once', async ({ page }) => {
  const api = await openRaw(page)
  await expect(rawText(page)).toHaveValue(/connect/)
  await page.getByRole('switch', { name: 'Storage plugin loading' }).click()
  const reads = () => api.calls.filter(c => c.method === 'GET' && c.path === '/api/config').length
  const before = reads()
  await bar(page).getByRole('button', { name: 'Reload' }).click()
  await page.getByRole('dialog', { name: 'Discard your changes?' }).getByRole('button', { name: 'Discard' }).click()
  await expect(bar(page)).toContainText('No unsaved changes.')
  await page.waitForLoadState('networkidle')
  expect(reads() - before).toBe(1)
})

for (const theme of ['light', 'dark'] as const) {
  test(`the blocked state reads well at 390 px, ${theme}`, async ({ page }) => {
    await page.setViewportSize({ width: 390, height: 844 })
    await setTheme(page, theme)
    await openRaw(page)
    await rawText(page).fill('{ mode: "router" }')
    await expect(page.getByText('Save or discard the raw config text first')).toBeVisible()
    expect(await sidewaysScroll(page)).toBeLessThanOrEqual(0)
    expect(await lowContrast(page), theme).toEqual([])
  })
}
