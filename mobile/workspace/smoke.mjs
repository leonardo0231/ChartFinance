import { execFileSync, spawn } from 'node:child_process'
import { once } from 'node:events'
import { mkdtempSync, rmSync } from 'node:fs'
import { createRequire } from 'node:module'
import { createServer } from 'node:net'
import { tmpdir } from 'node:os'
import { join } from 'node:path'
import { setTimeout as delay } from 'node:timers/promises'
import { fileURLToPath } from 'node:url'

const root = fileURLToPath(new URL('../..', import.meta.url))
const require = createRequire(join(root, 'web', 'package.json'))
const { chromium, devices, expect } = require('@playwright/test')
const python = join(root, '.venv', 'Scripts', 'python.exe')

async function testPort() {
  const server = createServer().listen(0, '127.0.0.1')
  await once(server, 'listening')
  const { port } = server.address()
  server.close()
  await once(server, 'close')
  return port
}

async function waitFor(url, child) {
  for (let i = 0; i < 80; i++) {
    if (child.exitCode !== null) throw new Error(`Service exited before ${url} became ready.`)
    try { if ((await fetch(url, { signal: AbortSignal.timeout(500) })).ok) return }
    catch { /* The local process is still starting. */ }
    await delay(250)
  }
  throw new Error(`Timed out waiting for ${url}.`)
}

const home = mkdtempSync(join(tmpdir(), 'chartfinance-mobile-smoke-'))
const backend = await testPort()
const gateway = await testPort()
const origin = `http://127.0.0.1:${gateway}`
const env = { ...process.env, PYTHONPATH: join(root, 'backend'), CF_HOME: home, CF_PORT: String(backend),
  CF_SOURCE: 'fixture', CF_DEV: '0', CF_DISABLE_BROKER_ORDERS: '1', CF_ALLOW_LIVE: '0', CF_LLM_API_KEY: '' }
const children = []
let browser
function start(args) {
  const child = spawn(python, args, { cwd: root, env, windowsHide: true, stdio: ['ignore', 'ignore', 'inherit'] })
  children.push(child)
  return child
}

try {
  const service = start(['-m', 'chartfinance.cli', 'serve'])
  await waitFor(`http://127.0.0.1:${backend}/api/health`, service)
  const relay = start(['mobile/host/gateway.py', '--backend-port', String(backend), '--port', String(gateway)])
  await waitFor(`${origin}/mobile/health`, relay)
  browser = await chromium.launch({ channel: process.env.CF_E2E_BROWSER || 'msedge' })
  const context = await browser.newContext({ ...devices['Pixel 7'], baseURL: origin, viewport: { width: 375, height: 780 } })
  await context.addInitScript(() => {
    window.workspaceMessages = []
    window.ReactNativeWebView = { postMessage: value => window.workspaceMessages.push(JSON.parse(value)) }
  })
  const page = await context.newPage()
  const errors = []
  const models = []
  page.on('pageerror', error => errors.push(error.message))
  page.on('request', request => { if (request.url().includes('/api/v1/market-brief')) models.push(request.url()) })

  await page.goto('/')
  await expect(page.getByRole('heading', { name: 'Connect to ChartFinance' })).toBeVisible()
  expect(await page.evaluate(() => window.workspaceMessages.find(msg => msg.type === 'pairing-required'))).toBeTruthy()
  const ticket = execFileSync(python, ['-m', 'chartfinance.cli', 'ticket'], { cwd: root, env, encoding: 'utf8' }).trim()
  await page.goto('about:blank')
  await page.goto('/#ticket=' + ticket)
  await expect(page.getByRole('heading', { name: 'Market workspace' })).toBeVisible()
  await expect(page.getByText(/[1-9][\d,]* bars loaded/).first()).toBeVisible()
  await expect(page.getByRole('navigation', { name: 'Pages' }).getByRole('link')).toHaveCount(5)
  await expect(page.getByRole('button', { name: 'Market brief' })).toHaveCount(0)
  expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBe(375)
  await expect.poll(() => page.evaluate(() => window.workspaceMessages.some(msg => msg.type === 'ready'))).toBe(true)
  const screenshot = process.env.CF_MOBILE_SCREENSHOT
  if (screenshot) await page.screenshot({ path: screenshot })
  console.log('Pairing, five-tab workspace, price chart and portrait width passed')

  await page.getByRole('button', { name: 'Analysis', exact: true }).click()
  await expect(page.getByRole('button', { name: 'Capture analysis' })).toBeEnabled()
  await page.getByRole('button', { name: 'Capture analysis' }).click()
  await expect(page.getByRole('heading', { name: 'Written analysis' })).toBeVisible({ timeout: 15_000 })
  await expect(page.getByRole('heading', { name: 'Market state' })).toBeVisible()
  await expect(page.getByRole('group', { name: 'Chart annotations' }).getByRole('button')).toHaveCount(3)
  await expect(page.getByRole('button', { name: 'Filter models' })).toHaveCount(0)
  expect(models).toEqual([])
  console.log('Deterministic analysis capture passed')

  await page.getByRole('link', { name: 'Editor' }).click()
  const source = page.getByLabel('Python source')
  await expect.poll(() => source.inputValue()).not.toBe('')
  await page.getByRole('button', { name: 'Indent', exact: true }).click()
  await expect(page.getByText('Unsaved draft')).toBeVisible()
  await source.fill('def invalid Python')
  await page.getByRole('button', { name: 'Validate', exact: true }).click()
  const diagnostic = page.locator('.diagnostic').first()
  await expect(diagnostic).toBeVisible()
  await diagnostic.click()
  await expect(source).toBeFocused()
  console.log('Touch source editing, validation and diagnostics passed')

  await page.getByRole('button', { name: 'Research mode' }).click()
  const mode = page.getByRole('dialog', { name: 'Execution mode' })
  await expect.poll(() => page.evaluate(() => window.workspaceMessages.some(msg => msg.type === 'dialog' && msg.open))).toBe(true)
  await mode.getByRole('radio', { name: /^Paper/ }).check()
  await mode.getByRole('button', { name: 'Use Paper mode' }).click()
  await expect(page.getByRole('button', { name: 'Paper mode' })).toBeVisible()
  await expect.poll(() => page.evaluate(() => window.workspaceMessages.some(msg => msg.type === 'dialog' && !msg.open))).toBe(true)
  await page.getByRole('link', { name: 'Signals', exact: true }).click()
  const automation = page.getByRole('region', { name: 'Strategy automation' })
  await automation.getByText('New deployment', { exact: true }).click()
  await automation.getByLabel('Strategy', { exact: true }).selectOption({ label: 'EMA Crossover' })
  await automation.getByLabel('Symbol', { exact: true }).selectOption('EURUSD')
  await automation.getByLabel('Timeframe', { exact: true }).selectOption('M1')
  await automation.getByLabel('Policy', { exact: true }).selectOption('execute')
  await automation.getByLabel('Lots', { exact: true }).fill('0.01')
  await automation.getByRole('button', { name: 'Save deployment' }).click()
  await automation.getByRole('button', { name: 'Arm Paper execution' }).click()
  await expect(automation.getByText('ARMED', { exact: true })).toBeVisible({ timeout: 15_000 })
  await automation.getByRole('button', { name: 'Disarm strategy' }).click()
  await expect(automation.getByText('DISARMED', { exact: true })).toBeVisible()
  console.log('Saved strategy deployment, Paper authorization and disarm passed')

  await page.getByRole('link', { name: 'Backtests', exact: true }).click()
  await page.getByRole('button', { name: 'Run backtest' }).click()
  await expect(page.getByRole('button', { name: 'CSV', exact: true })).toBeVisible({ timeout: 30_000 })
  await page.getByRole('button', { name: 'CSV', exact: true }).click()
  await expect.poll(() => page.evaluate(() => window.workspaceMessages.some(msg =>
    msg.type === 'export' && msg.name === 'chartfinance-backtest.csv' && msg.mime === 'text/csv' && msg.data.length > 20))).toBe(true)
  await page.getByRole('button', { name: 'JSON', exact: true }).click()
  await expect.poll(() => page.evaluate(() => window.workspaceMessages.some(msg =>
    msg.type === 'export' && msg.name === 'chartfinance-backtest.json' && msg.mime === 'application/json' && !!JSON.parse(msg.data)))).toBe(true)
  console.log('Backtest and CSV/JSON Android sharing messages passed')

  await page.getByRole('link', { name: 'Markets', exact: true }).click()
  await page.getByRole('button', { name: 'Replay', exact: true }).click()
  await expect(page.getByRole('heading', { name: 'Market replay' })).toBeVisible({ timeout: 15_000 })
  await expect(page.getByRole('button', { name: 'Step replay' })).toBeEnabled()
  await page.getByRole('button', { name: 'Exit replay' }).click()
  await expect(page.getByRole('heading', { name: 'Market workspace' })).toBeVisible()
  await page.getByRole('button', { name: 'Layout', exact: true }).click()
  await page.getByRole('button', { name: 'Layout 2 charts' }).click()
  const charts = page.getByRole('region', { name: / chart$/ })
  await expect(charts).toHaveCount(2)
  const layout = await page.locator('.workspace-chart-area .layout-2').boundingBox()
  const second = await charts.nth(1).boundingBox()
  expect(second.y + second.height).toBeLessThanOrEqual(layout.y + layout.height + 1)
  await page.route('**/api/v1/status', route => route.fulfill({ status: 503, json: { message: 'Fixture disconnected' } }))
  await expect.poll(() => page.evaluate(() => window.workspaceMessages.some(msg => msg.type === 'connection-lost')),
    { timeout: 10_000 }).toBe(true)
  await page.unroute('**/api/v1/status')
  await expect.poll(() => page.evaluate(() => window.workspaceMessages.at(-1)?.type), { timeout: 10_000 }).toBe('status')
  console.log('Replay, navigation, two-chart portrait layout and connection recovery passed')

  const chart = charts.first()
  await chart.getByLabel('Chart symbol').selectOption('XAUUSD')
  await chart.getByLabel('Timeframe').selectOption('M5')
  await page.getByRole('button', { name: 'Indicators', exact: true }).click()
  const picker = page.getByRole('dialog', { name: 'Indicators' })
  const pineScript = 'XAUUSD Pro v3.0 - Smart Zones'
  const worker = page.waitForResponse(response => response.ok() && /\/assets\/pine-worker-[\w-]+\.js$/.test(response.url()))
  await picker.getByRole('button', { name: 'Add ' + pineScript, exact: true }).click()
  await worker
  await picker.getByRole('button', { name: 'Close indicators' }).click()
  await chart.getByRole('button', { name: pineScript + ' settings' }).click()
  const settings = page.getByRole('dialog', { name: pineScript + ' settings' })
  await expect(settings.getByLabel('Show EMAs')).toBeVisible({ timeout: 20_000 })
  await page.evaluate(() => document.querySelector('dialog[open]').requestClose())
  await expect(settings).toHaveCount(0)
  expect(errors).toEqual([])
  console.log('Pine worker and mobile modal dismissal passed')
} finally {
  await browser?.close()
  if (children[0]?.exitCode === null) {
    try { execFileSync(python, ['-m', 'chartfinance.cli', 'stop'], { cwd: root, env, timeout: 12_000, stdio: 'ignore' }) }
    catch { /* The process may already have stopped. */ }
  }
  for (const child of children.reverse()) {
    if (child.exitCode !== null) continue
    const stopped = once(child, 'exit')
    child.kill()
    await stopped
  }
  try { rmSync(home, { recursive: true, maxRetries: 3, retryDelay: 150 }) }
  catch { console.warn(`Fixture data remains in ${home}`) }
}
