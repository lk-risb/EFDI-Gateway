import { expect, test } from '@playwright/test'
import { fail, stubApi } from './stub'
import { healthy } from './fixtures'
import { lowContrast, setTheme, sidewaysScroll, smallTargets, unnamed } from './a11y'

const settings = { log_level: 'info', rtmp_enabled: true, rtsp_enabled: true, rtsp_tcp_only: true, webrtc_enabled: true, webrtc_encryption: false, srt_enabled: false, srt_publish_passphrase_set: true, record_segment_minutes: 1, record_retention_minutes: 10 }
const video = { ...healthy, 'GET /api/streams': [{ name: 'drone1', ready: false, tracks: [], readers: 0, bytes_received: null }], 'GET /api/streams/klv': { streams: {} }, 'GET /api/streams/config': settings, 'GET /api/streams/drone1/recordings': [] }

test('F3, F17: a failed video wall is an error, and unread settings cannot be saved over', async ({ page }) => {
  await stubApi(page, 'superadmin', { ...video, 'GET /api/streams': fail(), 'GET /api/streams/config': fail() })
  await page.goto('/terminal')
  await expect(page.getByRole('button', { name: 'Retry' })).toHaveCount(1)
  for (const text of [/No drone feeds/, /0 active/]) await expect(page.getByText(text)).toHaveCount(0)
  await page.getByRole('button', { name: 'mediamtx settings' }).click()
  await expect(page.getByRole('button', { name: 'Retry' })).toHaveCount(2)
  await expect(page.getByRole('button', { name: /Save/ })).toHaveCount(0)
  await expect(page.getByRole('switch')).toHaveCount(0)
  await page.waitForTimeout(11000)
  expect(await page.locator('[data-sonner-toast]').count()).toBeLessThanOrEqual(1)
})

test('F5, F8, F10, F24: video wall and its settings at 390 px', async ({ page }) => {
  await page.setViewportSize({ width: 390, height: 844 })
  for (const theme of ['light', 'dark'] as const) {
    await setTheme(page, theme)
    await stubApi(page, 'superadmin', video)
    await page.goto('/terminal')
    await page.getByRole('button', { name: 'mediamtx settings' }).click()
    await expect(page.getByRole('button', { name: 'Clear passphrase' })).toBeVisible()
    expect(await unnamed(page)).toEqual([])
    expect(await smallTargets(page)).toEqual([])
    expect(await sidewaysScroll(page)).toBeLessThanOrEqual(0)
    expect(await lowContrast(page), theme).toEqual([])
    await page.getByRole('button', { name: /Enlarge drone1/ }).press('Enter')
    await expect(page.getByRole('dialog', { name: 'drone1' })).toBeVisible()
    expect(await smallTargets(page)).toEqual([])
  }
})
