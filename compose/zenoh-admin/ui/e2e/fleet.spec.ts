import { expect, test, type Page } from '@playwright/test'
import { fail, stubApi } from './stub'
import { fleetPage, healthy } from './fixtures'
import { lowContrast, setTheme, sidewaysScroll, smallTargets, unnamed } from './a11y'

const EDGE = '/edge-routers', GATEWAYS = '/gateways'
const tab = (page: Page, name: string) => page.getByRole('tab', { name, exact: true }).click()
const open = async (page: Page, overrides = {}, role: 'superadmin' | 'admin' = 'superadmin', path = EDGE) => {
  const api = await stubApi(page, role, { ...healthy, ...fleetPage, ...overrides })
  const native: string[] = []
  page.on('dialog', d => { native.push(d.message()); void d.dismiss() })
  await page.goto(path)
  const at = async (where: string, name?: string) => { await page.goto(where); if (name) await tab(page, name) }
  return { ...api, native, at, sent: (key: string) => api.calls.filter(c => `${c.method} ${c.path}` === key) }
}

test('the old fleet address opens Edge routers', async ({ page }) => {
  await open(page, {}, 'superadmin', '/fleet')
  await expect(page).toHaveURL(/\/edge-routers$/)
  await expect(page.getByRole('heading', { level: 1, name: 'Edge routers' })).toBeVisible()
})

test('each page holds one job: routers on one, gateways on the other', async ({ page }) => {
  const api = await open(page)
  await expect(page.getByRole('tablist', { name: 'Edge router sections' }).getByRole('tab')).toHaveText(['Routers', 'Commands', 'Rollout', 'Setup'])
  await expect(page.getByRole('region', { name: 'Waiting routers' })).toBeVisible()
  await page.waitForTimeout(500)
  for (const path of ['/api/gateway-sync', '/api/gateway-sync/fleet', '/api/backups', '/api/host/health-check']) expect(api.sent(`GET ${path}`), path).toHaveLength(0)
  await api.at(GATEWAYS)
  await expect(page.getByRole('heading', { level: 1, name: 'Gateways' })).toBeVisible()
  await expect(page.getByRole('tablist', { name: 'Gateway sections' }).getByRole('tab')).toHaveText(['Status', 'Gateway Sync', 'Backups', 'Maintenance'])
})

test('F3, F17, F37: with every load failing each card says so and nothing can be saved', async ({ page }) => {
  const failed = Object.fromEntries(Object.keys(fleetPage).filter(k => k.startsWith('GET')).map(k => [k, fail()]))
  const api = await open(page, failed)
  // The count of Retry buttons on each tab: every card that loads says for itself that it failed.
  const pages: [string, [string, number, string[]][]][] = [
    [EDGE, [['Routers', 2, ['Save declared release']], ['Commands', 1, []], ['Rollout', 1, ['Publish intent']], ['Setup', 3, ['Save signers', 'Save deploy credentials']]]],
    [GATEWAYS, [['Status', 3, []], ['Gateway Sync', 1, ['Save gateways']], ['Backups', 1, []], ['Maintenance', 1, []]]],
  ]
  for (const [path, tabs] of pages) {
    await api.at(path)
    for (const [name, retries, saves] of tabs) {
      await tab(page, name)
      await expect(page.getByRole('button', { name: 'Retry' }), name).toHaveCount(retries)
      for (const save of saves) await expect(page.getByRole('button', { name: save })).toBeDisabled()
    }
    for (const text of [/Loading…/, 'No routers in the register.', 'No fleet job has been started.', /No edge routers are listed/, /Not set/]) await expect(page.getByText(text)).toHaveCount(0)
    await page.waitForTimeout(4000)
    // The job list is the one load here that raises a toast; on Gateways every card only says so itself.
    await expect(page.locator('[data-sonner-toast]')).toHaveCount(path === EDGE ? 1 : 0)
  }
})

test('F29: an admin does not call what only a superadmin may', async ({ page }) => {
  const api = await open(page, {}, 'admin')
  await expect(page.getByText('xx/org/unit/site-a-edge').first()).toBeVisible()
  await api.at(GATEWAYS)
  await expect(page.getByRole('tablist', { name: 'Gateway sections' }).getByRole('tab')).toHaveText(['Status', 'Gateway Sync'])
  await expect(page.getByText('xx/org/unit/gateway2')).toBeVisible()
  await page.waitForTimeout(500)
  expect(api.sent('GET /api/backups')).toHaveLength(0)
  expect(api.sent('GET /api/deploy-credentials')).toHaveLength(0)
  expect(api.sent('GET /api/host/health-check')).toHaveLength(0)
})

const ASKS: [string, [string, string], (p: Page) => Promise<void>, RegExp, string, string][] = [
  ['approve an edge', [EDGE, 'Routers'], p => p.getByRole('button', { name: 'Approve' }).click(), /Add xx\/org\/unit\/site-c-edge/, 'Approve', 'POST /api/fleet/pending/site-c-edge/approve'],
  ['revoke a router', [EDGE, 'Setup'], p => p.getByLabel('State of site-a-edge').selectOption('revoked').then(() => {}), /Revoke site-a-edge/, 'Revoke', 'PUT /api/fleet/registry/site-a-edge'],
  ['restore a backup', [GATEWAYS, 'Backups'], async p => { await p.getByLabel(/^Passphrase/).fill('a-long-passphrase'); await p.getByRole('button', { name: 'Restore' }).click() }, /Restore efdi-state-1/, 'Restore', 'POST /api/backups/restore'],
  ['run the health check', [GATEWAYS, 'Status'], p => p.getByRole('button', { name: 'Run health check' }).click(), /Run the health check/, 'Run', 'POST /api/host/health-check'],
  ['remove deploy credentials', [EDGE, 'Setup'], p => p.getByRole('button', { name: 'Remove', exact: true }).click(), /deploy credentials/, 'Remove', 'DELETE /api/deploy-credentials'],
  ['update this gateway', [GATEWAYS, 'Status'], p => p.getByRole('button', { name: 'Update gateway now' }).click(), /v0\.2\.0/, 'Update', 'POST /api/fleet/signers/gateway-update'],
  ['roll back this gateway', [GATEWAYS, 'Maintenance'], p => p.getByRole('button', { name: 'Roll back gateway' }).click(), /previous version/, 'Roll back', 'POST /api/fleet/signers/gateway-update'],
  ['patch this gateway', [GATEWAYS, 'Maintenance'], p => p.getByRole('button', { name: 'Patch gateway OS' }).click(), /Patch the operating system/, 'Patch', 'POST /api/fleet/signers/gateway-update'],
  ['publish an intent', [EDGE, 'Rollout'], p => p.getByRole('button', { name: 'Publish intent' }).click(), /intent version 3/, 'Publish', 'PUT /api/fleet/intent'],
  ['save gateways', [GATEWAYS, 'Gateway Sync'], p => p.getByRole('button', { name: 'Save gateways' }).click(), /Save 1 gateway/, 'Save', 'PUT /api/gateway-sync/members'],
]
for (const [what, [path, name], press, question, confirm, key] of ASKS) {
  test(`${what}: asks in the page, cancel sends nothing, a refusal shows in the dialog`, async ({ page }) => {
    const api = await open(page, { [key]: fail(400, 'The gateway said no') }, 'superadmin', path)
    await tab(page, name)
    await press(page)
    const dialog = page.getByRole('dialog', { name: question })
    await expect(dialog).toBeVisible()
    await dialog.getByRole('button', { name: 'Cancel' }).click()
    expect(api.sent(key)).toHaveLength(0)
    await press(page)
    await page.getByRole('dialog').getByRole('button', { name: confirm }).click()
    await expect(page.getByRole('dialog').getByRole('alert')).toHaveText('The gateway said no')
    expect(api.sent(key)).toHaveLength(1)
    expect(api.native).toEqual([])
  })
}

test('removing a quiet router needs a reason and the exact words CUT name', async ({ page }) => {
  const api = await open(page)
  await page.getByRole('button', { name: 'Remove xx/org/unit/site-b-edge' }).click()
  const dialog = page.getByRole('dialog')
  const go = () => dialog.getByRole('button', { name: 'Remove' }).click()
  await dialog.getByLabel(/Why is it removed/).fill('gone for good')
  for (const wrong of ['cut site-b-edge', 'CUT site-b-edge ', 'CUT site-b']) {
    await dialog.getByLabel(/Type CUT site-b-edge/).fill(wrong)
    await go()
    await expect(dialog.getByRole('alert')).toBeVisible()
  }
  expect(api.sent('POST /api/config/cut')).toHaveLength(0)
  await dialog.getByLabel(/Type CUT site-b-edge/).fill('CUT site-b-edge')
  await go()
  await expect.poll(() => api.sent('POST /api/config/cut').map(c => c.body)).toEqual([{ kind: 'edge', name: 'site-b-edge', reason: 'gone for good', confirm: 'CUT site-b-edge' }])
})

for (const [what, path, name, label, typed, url] of [
  ['the release tag', EDGE, 'Rollout', 'Release tag (optional)', 'v9.9.9', 'GET /api/fleet/intent'],
  ['the gateway list', GATEWAYS, 'Gateway Sync', /^Gateways, one per line/, 'x=https://x.example.org', 'GET /api/gateway-sync'],
] as const) {
  test(`a poll does not overwrite ${what} being typed`, async ({ page }) => {
    const api = await open(page, {}, 'superadmin', path)
    await tab(page, name)
    const box = page.getByLabel(label)
    await expect(box).not.toHaveValue('')
    await box.fill(typed)
    // Strict mode already asked twice at the start: wait for a poll made after the typing.
    const before = api.sent(url).length
    await expect.poll(() => api.sent(url).length, { timeout: 20_000 }).toBeGreaterThan(before)
    await page.waitForTimeout(500)          // the answers are applied
    await expect(box).toHaveValue(typed)
  })
}

for (const [what, path, name, label, button, confirm, read, write, changed] of [
  ['the intent', EDGE, 'Rollout', 'Release tag (optional)', 'Publish intent', 'Publish', 'GET /api/fleet/intent', 'PUT /api/fleet/intent', { release: 'v0.2.0' }],
  ['the gateway list', GATEWAYS, 'Gateway Sync', /^Gateways, one per line/, 'Save gateways', 'Save', 'GET /api/gateway-sync', 'PUT /api/gateway-sync/members', { members: [{ name: 'gateway3', url: 'https://gateway3.example.org' }] }],
] as const) {
  test(`a poll that brings someone else's change to ${what} does not make the old form new`, async ({ page }) => {
    const api = await open(page, {}, 'superadmin', path)
    await tab(page, name)
    await expect(page.getByLabel(label)).not.toHaveValue('')
    api.answers[read] = { ...(fleetPage[read] as object), ...changed, loaded_version: 'v2' }
    const before = api.sent(read).length
    await expect.poll(() => api.sent(read).length, { timeout: 20_000 }).toBeGreaterThan(before)
    await page.waitForTimeout(500)          // the answers are applied
    await page.getByRole('button', { name: button }).click()
    await page.getByRole('dialog').getByRole('button', { name: confirm }).click()
    await expect.poll(() => api.sent(write).map(c => c.headers['x-loaded-version'])).toEqual(['v1'])
  })
}

for (const [path, tabs] of [[EDGE, ['Routers', 'Commands', 'Rollout', 'Setup']], [GATEWAYS, ['Status', 'Gateway Sync', 'Backups', 'Maintenance']]] as const) {
  test(`F5, F8, F10, F24: ${path}, filled and open, at 390 px`, async ({ page }) => {
    await page.setViewportSize({ width: 390, height: 844 })
    for (const theme of ['light', 'dark'] as const) {
      await setTheme(page, theme)
      await open(page, {}, 'superadmin', path)
      for (const name of tabs) {
        await tab(page, name)
        if (name === 'Commands') {
          await page.getByRole('form', { name: 'Many routers' }).getByLabel(/^Action/).selectOption('config')
          await page.getByRole('button', { name: /done/ }).click()
          await expect(page.getByText('×1')).toBeVisible()
        }
        for (const region of ({ Routers: ['Edge routers: reported and declared', 'Waiting routers'], Commands: ['Fleet jobs'], Setup: ['Router register'], Status: ['Gateways'], 'Gateway Sync': ['Members'], Backups: ['Backups'] } as Record<string, string[]>)[name] ?? []) {
          await expect(page.getByRole('region', { name: region, exact: true })).toBeVisible()
        }
        expect(await lowContrast(page), `${theme} ${name}`).toEqual([])
        expect(await unnamed(page), name).toEqual([])
        expect(await smallTargets(page), name).toEqual([])
        expect(await sidewaysScroll(page), name).toBeLessThanOrEqual(0)
      }
    }
  })
}

test('the command to one router moved here from Network and still sends', async ({ page }) => {
  const api = await open(page)
  await tab(page, 'Commands')
  const form = page.getByRole('form', { name: 'One router' })
  await form.getByLabel('Edge namespace').fill('xx/org/unit/site-a-edge')
  await form.getByRole('button', { name: 'Send' }).click()
  await expect.poll(() => api.sent('POST /api/edge-control/send').map(c => c.body)).toEqual([{ target: 'xx/org/unit/site-a-edge', action: 'status', args: {} }])
})

test('F25: an empty router list links to the page that fills it', async ({ page }) => {
  await open(page, { 'GET /api/fleet/routers': { declared: null, routers: [] } })
  await expect(page.locator('main').getByRole('link', { name: 'Router settings' })).toBeVisible()
})

const behind = 'xx/org/inter1/site-a-edge'
const waiting = (name: string, via: Record<string, string | null>) => ({ name, address: '192.0.2.7', via: 'intent', first_seen: null, last_seen: null, ...via })

test('an edge waiting behind an inter is approved as its full root, the others as before', async ({ page }) => {
  const api = await open(page, {
    'GET /api/fleet/pending': { waiting: [waiting(behind, { behind: 'inter1' }), waiting('site-c-edge', { behind: null }), waiting('site-d-edge', {})], stale: [], stale_edge_days: 14, prefix: 'xx/org/unit' },
    [`POST /api/fleet/pending/${encodeURIComponent(behind)}/approve`]: {},
    'POST /api/fleet/pending/site-d-edge/approve': {},
  })
  const row = page.getByRole('row', { name: new RegExp(behind) })
  await expect(row).toContainText('behind inter1')
  await expect(page.getByText(/behind/)).toHaveCount(1)
  await expect(page.getByLabel(`Root to list for ${behind}`)).toHaveValue(behind)
  await expect(page.getByLabel('Root to list for site-d-edge')).toHaveValue('xx/org/unit/site-d-edge')
  await row.getByRole('button', { name: 'Approve' }).click()
  await page.getByRole('dialog', { name: `Add ${behind} to the Edge routers list?` }).getByRole('button', { name: 'Approve' }).click()
  await expect.poll(() => api.sent(`POST /api/fleet/pending/${encodeURIComponent(behind)}/approve`).map(c => c.body)).toEqual([{ root: behind }])
})

test('a full root in the register is one encoded part of the revoke address', async ({ page }) => {
  const key = `PUT /api/fleet/registry/${encodeURIComponent(behind)}`
  const api = await open(page, { 'GET /api/fleet/registry': { routers: [{ name: behind, state: 'enrolled', note: '', deadline: null, state_at: null }], states: ['enrolled', 'revoked'] }, [key]: {} })
  await tab(page, 'Setup')
  await page.getByLabel(`State of ${behind}`).selectOption('revoked')
  await page.getByRole('dialog').getByRole('button', { name: 'Revoke' }).click()
  await expect.poll(() => api.sent(key)).toHaveLength(1)
})
