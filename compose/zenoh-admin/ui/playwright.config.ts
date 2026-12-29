import { defineConfig } from '@playwright/test'

// Page behaviour on the Vite dev server with stubbed /api answers: no backend, no docker. E2E_PORT picks a free port.
const port = Number(process.env.E2E_PORT || 5193)

export default defineConfig({
  testDir: './e2e',
  timeout: 30_000,
  retries: process.env.CI ? 1 : 0,   // the first visit of a cold Vite server can reload once while it prepares dependencies
  expect: { timeout: 7_000 },
  reporter: 'line',
  use: { baseURL: `http://127.0.0.1:${port}` },
  webServer: {
    command: `pnpm exec vite --host 127.0.0.1 --port ${port} --strictPort`,
    url: `http://127.0.0.1:${port}`,
    reuseExistingServer: false,
  },
})
