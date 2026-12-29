import type { Page, Route } from '@playwright/test'

/** One answer: a JSON body, or a function for other statuses and for answers that change. */
export type Answer = unknown | ((call: Call) => { status?: number; body?: unknown })
export interface Call { method: string; path: string; body: unknown; headers: Record<string, string> }

export const fail = (status = 503, detail = 'Host control agent unavailable: <urlopen error [Errno 111] Connection refused>') =>
  () => ({ status, body: { detail } })

const b64 = (v: object) => Buffer.from(JSON.stringify(v)).toString('base64')

/**
 * Stubs every /api and /auth call and signs in: the console restores its session from POST /auth/refresh at start.
 * `answers` is keyed "METHOD /path" (no query); change it at any time to change what the server says next.
 */
export async function stubApi(page: Page, role: 'superadmin' | 'admin' | 'readonly' = 'superadmin', overrides: Record<string, Answer> = {}) {
  const calls: Call[] = []
  const unstubbed: string[] = []
  const token = `x.${b64({ role, username: 'operator', auth_provider: 'local' })}.x`
  const answers: Record<string, Answer> = {
    'POST /auth/refresh': { access_token: token },
    'POST /auth/logout': {},
    'GET /api/branding': { org_name: 'EFDI WebUI', accent_fill: '#004990', accent_fill_hover: '#0a5cb0', accent_text: '#ffffff', accent_ring: '#3a86d1', logo_url: null },
    'GET /api/device-labels': { labels: {} },
    ...overrides,
  }
  await page.route(url => url.pathname.startsWith('/api/') || url.pathname.startsWith('/auth/'), async (route: Route) => {
    const request = route.request()
    const call: Call = { method: request.method(), path: new URL(request.url()).pathname, body: undefined, headers: request.headers() }
    try { call.body = request.postDataJSON() } catch { call.body = request.postData() }
    calls.push(call)
    const key = `${call.method} ${call.path}`
    if (!(key in answers)) {
      unstubbed.push(key)
      return route.fulfill({ status: 404, json: { detail: 'Not Found' } })
    }
    const answer = answers[key]
    const out = typeof answer === 'function' ? (answer as (c: Call) => { status?: number; body?: unknown })(call) : { body: answer }
    return route.fulfill({ status: out.status ?? 200, json: out.body ?? {} })
  })
  return { answers, calls, unstubbed }
}
