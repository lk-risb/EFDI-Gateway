import { expect, test } from '@playwright/test'
import { createServer } from 'node:http'
import type { AddressInfo } from 'node:net'
import path from 'node:path'
import { fileURLToPath } from 'node:url'

// F28: Logs and Shell are WebSockets; the dev preview must pass them to the API.
test('the dev proxy passes a WebSocket upgrade under /api to the API', async () => {
  let upgraded = ''
  const api = createServer()
  api.on('upgrade', (request, socket) => { upgraded = request.url ?? ''; socket.end('HTTP/1.1 101 Switching Protocols\r\nUpgrade: websocket\r\nConnection: Upgrade\r\n\r\n') })
  await new Promise<void>(done => api.listen(0, '127.0.0.1', done))
  process.env.ZENOH_ADMIN_DEV_API_PORT = String((api.address() as AddressInfo).port)
  const root = path.join(path.dirname(fileURLToPath(import.meta.url)), '..')
  const { createServer: vite } = await import('vite')
  const dev = await vite({ root, configFile: path.join(root, 'vite.config.ts'), server: { host: '127.0.0.1', port: 0, strictPort: false }, logLevel: 'silent' })
  await dev.listen()
  try {
    const { port } = dev.httpServer!.address() as AddressInfo
    const socket = new WebSocket(`ws://127.0.0.1:${port}/api/logs?service=x`)
    await expect.poll(() => upgraded, { timeout: 5000 }).toBe('/api/logs?service=x')
    socket.close()
  } finally {
    await dev.close()
    api.close()
  }
})
