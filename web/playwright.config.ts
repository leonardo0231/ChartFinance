import { defineConfig, devices } from '@playwright/test'
import { mkdtempSync, rmSync } from 'node:fs'
import { tmpdir } from 'node:os'
import { basename, dirname, join, resolve } from 'node:path'
import { fileURLToPath } from 'node:url'

const root = fileURLToPath(new URL('..', import.meta.url))
const temp = resolve(tmpdir())
const prefix = 'chartfinance-e2e-'
const ownedHome = process.env.CF_E2E_HOME ? undefined : mkdtempSync(join(temp, prefix))
process.env.CF_E2E_HOME ||= ownedHome
process.env.CF_E2E_PYTHON ||= join(root, '.venv', 'Scripts', 'python.exe')
const port = process.env.CF_E2E_PORT || '18765'
const baseURL = `http://127.0.0.1:${port}`

if (ownedHome && dirname(ownedHome) === temp && basename(ownedHome).startsWith(prefix)) {
  process.once('exit', () => {
    try { rmSync(ownedHome, { recursive: true, force: true, maxRetries: 2, retryDelay: 100 }) }
    catch { process.stderr.write(`Browser test data remains in ${ownedHome}\n`) }
  })
}

export default defineConfig({
  testDir: './e2e',
  workers: 1,
  timeout: 60_000,
  expect: { timeout: 10_000 },
  reporter: 'list',
  use: {
    ...devices['Desktop Edge'],
    channel: process.env.CF_E2E_BROWSER || 'msedge',
    baseURL,
    viewport: { width: 1440, height: 1000 },
    trace: 'retain-on-failure',
    screenshot: 'only-on-failure',
  },
  webServer: {
    command: `"${process.env.CF_E2E_PYTHON}" -m chartfinance.cli serve`,
    cwd: root,
    env: { PYTHONPATH: join(root, 'backend'), CF_HOME: process.env.CF_E2E_HOME!, CF_PORT: port,
      CF_SOURCE: 'fixture', CF_DEV: '0' },
    url: `${baseURL}/api/health`,
    reuseExistingServer: false,
    stderr: 'pipe',
  },
})
