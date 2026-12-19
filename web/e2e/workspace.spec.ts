import { expect, test, type Locator, type Page } from '@playwright/test'
import { execFileSync } from 'node:child_process'
import { readFile } from 'node:fs/promises'
import { cpus, totalmem } from 'node:os'
import { join } from 'node:path'
import { fileURLToPath } from 'node:url'
import { signalExit, visibleSignalShapes } from '../src/features/ChartAnalysis'
import type { Bar, IndicatorVisual, Overlay } from '../src/types'

const root = fileURLToPath(new URL('../..', import.meta.url))
const charts = (page: Page) => page.getByRole('region', { name: / chart$/ })
const fixtures = ['EURUSD', 'GBPUSD', 'XAUUSD', 'USDJPY']

async function openWorkspace(page: Page) {
  const ticket = execFileSync(process.env.CF_E2E_PYTHON!, ['-m', 'chartfinance.cli', 'ticket'], {
    cwd: root, encoding: 'utf8',
    env: { ...process.env, CF_HOME: process.env.CF_E2E_HOME!, PYTHONPATH: join(root, 'backend') },
  }).trim()
  await page.goto('/#ticket=' + encodeURIComponent(ticket))
  await expect(page.getByLabel('Chart symbol').first()).toBeVisible()
  await expect(page.getByText(/[1-9][\d,]* bars loaded/).first()).toBeVisible()
}

async function setLayout(page: Page, count: number) {
  await page.getByRole('button', { name: 'Layout', exact: true }).click()
  await page.getByRole('button', { name: `Layout ${count} ${count === 1 ? 'chart' : 'charts'}`, exact: true }).click()
  await expect(charts(page)).toHaveCount(count)
}

test('keeps a Price Action entry visible until its exit is in the replay window', () => {
  const shape = (id: string, time: number): IndicatorVisual => ({ id, time, kind: 'shape', color: '#087f71',
    text: id, style: 'diamond', location: 'abovebar', size: 'small' })
  const entry = shape('0:long', 100)
  const partial = shape('0:tp1_long', 200)
  const exit = shape('0:tp2_long', 300)
  const nextEntry = shape('0:long', 300)
  const otherChartAttachment = shape('1:long', 100)
  const overlay: Overlay = { signals: [], plots: [{ id: '0:long_signal', title: 'Long signal price', kind: 'line',
    target: 'overlay', visible: false, points: [] }], visuals: [entry, otherChartAttachment, partial, exit, nextEntry] }
  expect(visibleSignalShapes(overlay, 200)?.filter(item => item.time <= 200)).toEqual([entry, otherChartAttachment, partial])
  expect(visibleSignalShapes(overlay, 300)).toEqual([otherChartAttachment, partial, exit, nextEntry])
})

test('resolves a protected market signal on a later closed candle', () => {
  const bar = (time: number, high: number, low: number, is_closed: boolean): Bar => ({ time, high, low, is_closed,
    open: 100, close: 100, tick_volume: 0, real_volume: 0, spread_points: 0, revision: 1 })
  const signal = { time: 100, side: 'buy', reason: '', sl: 95, tp: 110 }
  const entry = bar(100, 112, 94, true)
  expect(signalExit(signal, [entry, bar(200, 112, 94, false)])).toBeUndefined()
  expect(signalExit(signal, [entry, bar(200, 112, 94, true)])).toEqual({ time: 200, price: 95, label: 'SL' })
  expect(signalExit(signal, [entry, bar(200, 112, 98, true)])).toEqual({ time: 200, price: 110, label: 'TP' })
})

test('mirrors the overlay from two revisions of the same forming candle', async ({ page, request }) => {
  test.setTimeout(100_000)
  await openWorkspace(page)
  await setLayout(page, 1)
  const chart = charts(page).first()
  await chart.getByLabel('Chart symbol').selectOption('XAUUSD')
  await chart.getByLabel('Timeframe').selectOption('H1')
  await page.getByRole('button', { name: 'Indicators', exact: true }).click()
  const picker = page.getByRole('dialog', { name: 'Indicators' })
  await picker.getByRole('searchbox').fill('Simple Moving Average')
  const add = picker.getByRole('button', { name: 'Add Simple Moving Average' })
  await expect(add.or(picker.getByRole('button', { name: 'Simple Moving Average attached' }))).toBeVisible()
  if (await add.isVisible()) await add.click()
  await expect(picker.getByRole('button', { name: 'Simple Moving Average attached' })).toBeVisible()
  await picker.getByRole('button', { name: 'Close' }).click()

  const values = new Map<number, Set<number>>()
  page.on('response', async response => {
    if (!response.ok() || !response.url().endsWith('/previews') || !response.request().postDataJSON().live) return
    const data = await response.json()
    const point = data.provisional && data.plots[0]?.points.at(-1)
    if (!point) return
    const revisions = values.get(point.time) ?? new Set<number>()
    revisions.add(point.value)
    values.set(point.time, revisions)
  })
  const toggle = chart.getByRole('button', { name: 'Mirror to MT5' })
  await toggle.click()
  const codeInput = chart.getByRole('textbox', { name: 'MT5 pairing code' })
  const code = '1bdce4be9bb44e218507dac56908d35b'
  await codeInput.fill(code)
  await codeInput.press('Enter')
  await expect(codeInput).toHaveValue(code)
  const path = '/api/v1/mt5-mirror/feed'
  const headers = { 'X-Mirror-Code': code }
  const displayed = new Map<number, Set<number>>()
  // The fixture's rounded close can stay constant until the next minute.
  await expect.poll(async () => {
    const response = await request.get(path, { headers })
    if (!response.ok()) return false
    const rows = (await response.text()).split('\n')
    if (rows[1] !== 'CF1\tXAUUSD\tH1\t1') return false
    const plot = rows.filter(row => row.startsWith('O\tp0'))
    if (!plot.length) return false
    const last = plot.at(-1)!.split('\t')
    const time = Number(last[6]), price = Number(last[7])
    if (!values.get(time)?.has(price)) return false
    const revisions = displayed.get(time) ?? new Set<number>()
    revisions.add(price)
    displayed.set(time, revisions)
    return revisions.size >= 2
  }, { timeout: 75_000, intervals: [250, 500, 1000] }).toBe(true)
  await expect(chart.getByRole('status')).toHaveText('MT5 connected · Forming candle')

  await page.getByRole('link', { name: 'Editor', exact: true }).click()
  expect((await request.get(path, { headers })).status()).toBe(200)
  await page.getByRole('link', { name: 'Overview', exact: true }).click()
  await expect(chart.getByRole('textbox', { name: 'MT5 pairing code' })).toHaveValue(code)
  await toggle.click()
  await expect.poll(async () => (await request.get(path, { headers })).status()).toBe(404)
  const removed = page.waitForResponse(response => response.url().endsWith('/workspace') && response.ok() &&
    response.request().method() === 'PUT' && response.request().postDataJSON().document.charts[0].attachments.length === 0)
  await chart.getByRole('button', { name: 'Remove Simple Moving Average' }).click()
  await removed
})

test('renders Markov support and resistance zones across chart timeframes', async ({ page }) => {
  const errors: string[] = []
  page.on('pageerror', error => errors.push(error.message))
  await page.addInitScript(() => {
    const drawText = CanvasRenderingContext2D.prototype.fillText
    CanvasRenderingContext2D.prototype.fillText = function (text, x, y, width?) {
      if (/^(Support|Resistance) · Bounce \d+% · Break \d+% · \d+ touch/.test(text))
        document.body.dataset.scoredZonePainted = 'true'
      if (width === undefined) drawText.call(this, text, x, y)
      else drawText.call(this, text, x, y, width)
    }
  })
  await openWorkspace(page)
  await setLayout(page, 1)
  const chart = charts(page).first()
  await chart.getByLabel('Chart symbol').selectOption('XAUUSD')
  await chart.getByLabel('Timeframe').selectOption('M15')
  await page.getByRole('button', { name: 'Indicators', exact: true }).click()
  await page.getByRole('button', { name: 'Add Markov Support & Resistance', exact: true }).click()
  await page.getByRole('button', { name: 'Close indicators', exact: true }).click()
  const summary = chart.getByText(/^Zone probabilities/)
  await expect(summary).toBeVisible()
  await summary.focus()
  await summary.press('Enter')
  const zones = chart.getByRole('list', { name: 'Active support and resistance zones' })
  await expect(zones.getByText('Bounce', { exact: true }).first()).toBeVisible()
  await expect(zones.getByText('Break', { exact: true }).first()).toBeVisible()
  await expect(zones.getByText(/historical touches? · 6 M15 bars/).first()).toBeVisible()
  await expect(page.locator('body')).toHaveAttribute('data-scored-zone-painted', 'true')

  const daily = page.waitForResponse(response => response.ok() && response.url().endsWith('/previews') &&
    response.request().postDataJSON().timeframe === 'D1')
  await chart.getByLabel('Timeframe').selectOption('D1')
  expect((await (await daily).json()).diagnostics).toEqual([])
  await expect(summary).toBeVisible()
  if (!(await zones.isVisible())) await summary.click()
  await expect(zones.getByText(/historical touches? · 6 D1 bars/).first()).toBeVisible()
  await chart.getByRole('button', { name: 'Remove Markov Support & Resistance', exact: true }).click()
  await expect(summary).toBeHidden()
  expect(errors).toEqual([])
})

test('previews and exports Markov research and attaches the bundled revision', async ({ page }) => {
  await openWorkspace(page)
  await setLayout(page, 1)
  const chart = charts(page).first()
  await chart.getByLabel('Chart symbol').selectOption('XAUUSD')
  await chart.getByLabel('Timeframe').selectOption('M5')
  await page.getByRole('link', { name: 'Editor', exact: true }).click()
  await page.getByLabel('Script', { exact: true }).selectOption('markov-trend-channel')
  await page.getByRole('combobox', { name: 'Entry method', exact: true }).selectOption('retest')
  await page.getByLabel('Apply Markov filter').uncheck()
  await page.getByRole('button', { name: 'Preview', exact: true }).click()
  await expect(page.getByText(/forecasts scored/)).toBeVisible()
  const download = page.waitForEvent('download')
  await page.getByRole('button', { name: 'Download research JSON' }).click()
  const report = JSON.parse(await readFile((await (await download).path())!, 'utf8'))
  expect(report.market.symbol).toBe('XAUUSD')
  expect(report.parameters).toMatchObject({ entry: 'retest', markov_filter: false })
  expect(report.records.some((record: { event: string }) => record.event === 'markov')).toBe(true)

  const attached = page.waitForResponse(response => response.url().endsWith('/previews') && response.ok() &&
    Boolean(response.request().postDataJSON().revision_id))
  await page.getByRole('button', { name: 'Attach to XAUUSD', exact: true }).click()
  await page.getByRole('link', { name: 'Overview', exact: true }).click()
  expect((await (await attached).json()).diagnostics).toEqual([])
  await chart.getByLabel('Timeframe').selectOption('H1')
  await expect(chart.getByText(/requires an M5 chart/)).toBeVisible()
  await chart.getByRole('group', { name: 'Chart indicators' }).getByRole('button', { name: /^Remove / }).click()
  await expect(chart.getByText(/requires an M5 chart/)).toBeHidden()
  await chart.getByLabel('Timeframe').selectOption('M5')
  await page.getByRole('button', { name: 'Replay', exact: true }).click()
  await page.getByRole('button', { name: 'Replay editor', exact: true }).click()
  const replayPreview = page.waitForResponse(response => response.url().endsWith('/previews') && response.ok() &&
    Boolean(response.request().postDataJSON().snapshot_id))
  await page.getByRole('button', { name: 'Preview', exact: true }).click()
  const response = await replayPreview
  const result = await response.json()
  expect(result.diagnostics).toEqual([])
  expect(result.research.snapshot_id).toBeTruthy()
  expect(result.research.last_closed_bar).toBe(response.request().postDataJSON().cutoff)
  await page.getByRole('button', { name: 'Exit replay', exact: true }).click()
})

test('opens a ticketed local workspace and restores chart preferences', async ({ page, request, baseURL }) => {
  const denied = await request.get('/api/v1/status')
  expect(denied.status()).toBe(401)
  expect((await request.get('/api/v1/status', { headers: { Origin: 'https://foreign.example' } })).status()).toBe(403)

  const external: string[] = []
  const errors: string[] = []
  page.on('request', request => {
    if (request.url().startsWith('http') && new URL(request.url()).origin !== baseURL) external.push(request.url())
  })
  page.on('pageerror', error => errors.push(error.message))
  await openWorkspace(page)
  expect(new URL(page.url()).hash).toBe('')

  const chart = charts(page).first()
  await chart.getByLabel('Chart symbol').selectOption('GBPUSD')
  await chart.getByRole('button', { name: 'M15', exact: true }).click()
  await chart.getByLabel('Chart type').selectOption('Area')
  await expect(page.getByRole('region', { name: 'GBPUSD chart' })).toBeVisible()
  await expect(chart.getByText(/[1-9][\d,]* bars loaded/)).toBeVisible()
  const pageInHistory = page.waitForResponse(response => response.url().includes('/api/v1/bars?') &&
    new URL(response.url()).searchParams.has('cursor') && response.ok())
  await chart.getByRole('button', { name: 'Fit chart' }).click()
  expect((await (await pageInHistory).json()).bars.length).toBeGreaterThan(0)
  await expect(chart.getByText('1,200 bars loaded')).toBeVisible()
  await chart.getByRole('button', { name: 'Return to latest' }).click()

  const saveDrawing = page.waitForResponse(response => response.url().endsWith('/api/v1/workspace') &&
    response.request().method() === 'PUT' && response.ok() && response.request().postDataJSON().document.charts[0].drawings.length > 0)
  await chart.getByRole('button', { name: 'Draw horizontal line' }).click()
  await chart.locator('.chart-canvas').click()
  await saveDrawing
  await chart.getByRole('button', { name: 'Chart settings and drawings' }).click()
  await expect(chart.getByText('Level 1')).toBeVisible()
  await chart.getByRole('button', { name: 'Chart settings and drawings' }).click()

  const saveLayout = page.waitForResponse(response => response.url().endsWith('/api/v1/workspace') &&
    response.request().method() === 'PUT' && response.ok() && response.request().postDataJSON().document.layout === 4)
  await setLayout(page, 4)
  await saveLayout
  await page.reload()
  await expect(charts(page)).toHaveCount(4)
  await expect(charts(page).first().getByLabel('Chart symbol')).toHaveValue('GBPUSD')
  await expect(charts(page).first().getByLabel('Timeframe')).toHaveValue('M15')
  await expect(charts(page).first().getByLabel('Chart type')).toHaveValue('Area')
  await charts(page).first().getByRole('button', { name: 'Chart settings and drawings' }).click()
  await expect(charts(page).first().getByText('Level 1')).toBeVisible()
  expect(errors).toEqual([])
  expect(external).toEqual([])
})

test('reports a Python syntax location and attaches a saved revision to two charts', async ({ page, context, baseURL }) => {
  await openWorkspace(page)
  await setLayout(page, 2)
  await page.getByRole('link', { name: 'Editor', exact: true }).click()
  await expect(charts(page)).toHaveCount(0)
  await page.getByRole('button', { name: 'New script' }).click()
  await page.getByLabel('Script title').fill('Browser indicator')
  await page.getByRole('button', { name: 'Create', exact: true }).click()
  await expect(page.getByLabel('Script', { exact: true }).locator('option:checked')).toHaveText('Browser indicator')
  const code = page.locator('.monaco-editor .view-lines')
  await expect(code).not.toBeEmpty()
  await code.click()
  await page.keyboard.press('Control+a')
  await page.keyboard.insertText('def on_bar(:\n    pass')
  await page.getByRole('button', { name: 'Validate', exact: true }).click()
  await expect(page.locator('.diagnostic').first()).toHaveText(/^1:\d+ · /)

  await context.grantPermissions(['clipboard-read', 'clipboard-write'], { origin: baseURL })
  await page.evaluate(source => navigator.clipboard.writeText(source), [
    'META = indicator(title="Browser SMA", overlay=True, parameters={"length": Int(16, min=2)}, outputs=("browser_sma",))',
    '',
    'def on_bar(ctx):',
    '    length = ctx.parameters.length',
    '    if ctx.bars.count < length:',
    '        return None',
    '    return Plot(id="browser_sma", value=mean(ctx.close.last(length)))',
  ].join('\n'))
  await code.click()
  await page.keyboard.press('Control+a')
  await page.keyboard.press('Control+v')
  await page.getByRole('button', { name: 'Preview', exact: true }).click()
  await expect(page.getByText(/Draft preview/)).toBeVisible()
  await page.getByRole('button', { name: 'Save revision', exact: true }).click()
  await expect(page.getByText(/Revision \d+ saved/)).toBeVisible()
  await page.getByRole('button', { name: 'Attach to all charts', exact: true }).click()
  await expect(page.getByText('Revision attached to all visible charts')).toBeVisible()
  await page.getByRole('link', { name: 'Overview', exact: true }).click()
  await expect(charts(page)).toHaveCount(2)
  const remove = (chart: Locator) => chart.getByRole('group', { name: 'Chart indicators' }).getByRole('button', { name: /^Remove / })
  const first = remove(charts(page).nth(0))
  const second = remove(charts(page).nth(1))
  await expect(second).toBeVisible()
  const savedRemoval = page.waitForResponse(response => response.url().endsWith('/api/v1/workspace') && response.ok() &&
    response.request().method() === 'PUT' && response.request().postDataJSON().document.charts[0].attachments.length === 0)
  await first.click()
  await savedRemoval
  await page.reload()
  await expect(second).toBeVisible()
  await expect(first).toHaveCount(0)
})

test('renders the bundled Price Action Signals indicator and original settings', async ({ page }) => {
  const errors: string[] = []
  page.on('pageerror', error => errors.push(error.message))
  await page.addInitScript(() => {
    const { stroke, fill } = CanvasRenderingContext2D.prototype
    CanvasRenderingContext2D.prototype.stroke = function (...args: Parameters<typeof stroke>) {
      if (this.getLineDash().join() === '4,3' && ['#38bfa7', '#e0607e'].includes(String(this.strokeStyle)))
        document.body.dataset.structurePainted = 'true'
      Reflect.apply(stroke, this, args)
    }
    CanvasRenderingContext2D.prototype.fill = function (...args: Parameters<typeof fill>) {
      if (['#38bfa7', '#e0607e'].includes(String(this.fillStyle))) document.body.dataset.signalPainted = 'true'
      Reflect.apply(fill, this, args)
    }
  })
  await openWorkspace(page)
  await setLayout(page, 1)
  const chart = charts(page).first()
  await chart.getByLabel('Chart symbol').selectOption('XAUUSD')
  await chart.getByLabel('Timeframe').selectOption('M15')
  await chart.getByLabel('Chart type').selectOption('Candles')
  await page.getByRole('link', { name: 'Editor', exact: true }).click()
  await page.getByLabel('Script', { exact: true }).selectOption('pa-signals')
  await expect(page.getByLabel('Saved revision').locator('option:checked')).toHaveText(/^Revision 1/)
  await page.getByRole('button', { name: 'Validate', exact: true }).click()
  await expect(page.getByText('Validation passed')).toBeVisible()
  const depth = page.getByLabel('Limit entry retracement')
  await expect(depth).toHaveValue('0.705')
  await expect(depth).toHaveAttribute('max', '0.9')
  await expect(page.getByLabel('Move stop to entry after TP1')).toBeChecked()
  await depth.fill('0.72')
  const preview = page.waitForResponse(response => response.url().endsWith('/previews') && response.ok())
  await page.getByRole('button', { name: 'Preview', exact: true }).click()
  const response = await preview
  expect(response.request().postDataJSON().parameters.depth).toBe(0.72)
  const overlay = await response.json()
  expect(overlay.diagnostics).toEqual([])
  expect(new Set(overlay.visuals.map((item: { kind: string }) => item.kind))).toEqual(new Set(['zone', 'segment', 'shape']))
  await expect(page.getByText(/Draft preview/)).toBeVisible()
  await page.getByRole('button', { name: 'View preview on chart' }).click()
  await expect(page.locator('body')).toHaveAttribute('data-structure-painted', 'true')
  await expect(page.locator('body')).toHaveAttribute('data-signal-painted', 'true')
  const clearPreview = chart.getByRole('button', { name: 'Clear indicator preview' })
  await clearPreview.click()
  await expect(clearPreview).toHaveCount(0)
  const attached = page.waitForResponse(response => response.url().endsWith('/previews') && response.ok() &&
    Boolean(response.request().postDataJSON().revision_id))
  await page.getByRole('link', { name: 'Editor', exact: true }).click()
  await page.getByRole('button', { name: 'Attach to XAUUSD', exact: true }).click()
  await expect(page.getByText('Revision attached to XAUUSD')).toBeVisible()
  await page.getByRole('link', { name: 'Overview', exact: true }).click()
  await attached
  await expect(chart.locator('.chart-canvas canvas').first()).toBeVisible()
  expect(errors).toEqual([])
})

test('loads indicators in a dedicated replay and keeps future bars off the chart', async ({ page }) => {
  await page.addInitScript(() => {
    const stroke = CanvasRenderingContext2D.prototype.stroke
    CanvasRenderingContext2D.prototype.stroke = function (...args: Parameters<typeof stroke>) {
      if (this.strokeStyle === '#818cf8' && location.pathname === '/replay')
        document.body.dataset.smaPainted = 'true'
      Reflect.apply(stroke, this, args)
    }
  })
  await openWorkspace(page)
  await page.getByRole('button', { name: 'Indicators', exact: true }).click()
  const picker = page.getByRole('dialog', { name: 'Indicators' })
  await picker.getByRole('searchbox').fill('Simple Moving Average')
  const add = picker.getByRole('button', { name: 'Add Simple Moving Average' })
  await expect(add.or(picker.getByRole('button', { name: 'Simple Moving Average attached' }))).toBeVisible()
  if (await add.count()) await add.click()
  await expect(picker.getByRole('button', { name: 'Simple Moving Average attached' })).toBeVisible()
  await picker.getByRole('button', { name: 'Close indicators' }).click()
  const scripts = await (await page.request.get('/api/v1/scripts')).json()
  const sma = scripts.find((script: { id: string }) => script.id === 'sma').latest_revision
  const replayOverlay = page.waitForResponse(response => response.url().endsWith('/previews') &&
    response.request().postDataJSON().revision_id === sma && response.request().postDataJSON().snapshot_id &&
    response.request().postDataJSON().show_warmup)
  await page.getByRole('button', { name: 'Replay', exact: true }).click()
  const playhead = page.getByRole('slider', { name: 'Replay position' })
  await expect(playhead).toBeVisible()
  await expect(page).toHaveURL(/\/replay\?/)
  await expect(page.getByRole('heading', { name: 'Market replay' })).toBeVisible()
  await expect(page.getByRole('button', { name: 'Order ticket' })).toHaveCount(0)
  await expect(charts(page)).toHaveCount(1)
  await expect(charts(page).first().getByLabel('Timeframe')).toBeDisabled()
  const payload = await (await replayOverlay).json()
  expect(payload.diagnostics).toEqual([])
  expect(payload.plots.find((plot: { id: string }) => plot.id === 'sma')?.points.length).toBeGreaterThan(300)
  await expect(page.locator('body')).toHaveAttribute('data-sma-painted', 'true')
  const first = Number(await playhead.inputValue())
  await expect(charts(page).first().locator('.chart-footer')).toContainText((first + 1).toLocaleString() + ' bars loaded')
  await page.getByRole('button', { name: 'Step replay' }).click()
  await expect(playhead).toHaveValue(String(first + 1))
  await expect(charts(page).first().locator('.chart-footer')).toContainText((first + 2).toLocaleString() + ' bars loaded')
  await page.getByRole('button', { name: 'Reset replay' }).click()
  await expect(playhead).toHaveValue(String(first))
  await page.reload()
  await expect(playhead).toHaveValue(String(first))
  await expect(page.locator('body')).toHaveAttribute('data-sma-painted', 'true')
  await page.getByRole('button', { name: 'Exit replay' }).click()
  await expect(playhead).not.toBeVisible()
})

test('draws Paper order levels, closes the position, and stops execution', async ({ page }) => {
  const errors: string[] = []
  page.on('pageerror', error => errors.push(error.message))
  await openWorkspace(page)
  await page.getByRole('button', { name: 'Show sidebar', exact: true }).click()
  await page.getByRole('button', { name: 'Order ticket', exact: true }).click()
  const ticket = page.getByRole('region', { name: 'Order ticket' })
  await ticket.getByRole('button', { name: 'Change execution mode' }).click()
  const modeDialog = page.getByRole('dialog', { name: 'Execution mode' })
  await modeDialog.getByRole('radio', { name: /^Paper/ }).check()
  await modeDialog.getByRole('button', { name: 'Use Paper mode' }).click()
  await expect(page.getByRole('button', { name: 'Paper mode', exact: true })).toBeVisible()
  await ticket.getByRole('button', { name: 'Preview market order' }).click()
  const approval = ticket.getByRole('region', { name: 'Order preview' })
  await expect(approval.getByText('Paper market order', { exact: true })).toBeVisible()
  await approval.getByRole('button', { name: 'Confirm buy', exact: true }).click()
  const chart = charts(page).first()
  await chart.getByRole('button', { name: 'Chart settings and drawings' }).click()
  await expect(chart.locator('.drawing-row').getByText(/^Buy [\d.]+$/)).toBeVisible()
  await expect.poll(async () => (await (await page.request.get('/api/v1/trade/chart-orders')).json()).fills[0]?.closing).toBe(false)
  await page.getByRole('link', { name: 'Orders', exact: true }).click()
  await page.getByRole('button', { name: 'New order', exact: true }).click()
  const ordersTicket = page.getByRole('complementary', { name: 'New order' })
  await expect(ordersTicket.getByLabel('Instrument')).toBeVisible()
  await expect(ordersTicket.getByRole('button', { name: 'Preview market order' })).toBeEnabled()
  await page.getByRole('button', { name: 'Hide order ticket' }).click()
  const close = page.getByRole('button', { name: /^Close [A-Z]+ buy position$/ })
  await expect(close).toBeVisible()
  await expect(page.getByText('FILLED', { exact: true }).first()).toBeVisible()
  await close.click()
  await page.getByRole('button', { name: 'Confirm close', exact: true }).click()
  await expect(page.getByText('No open positions.')).toBeVisible()
  await page.getByRole('link', { name: 'Overview', exact: true }).click()
  await chart.getByRole('button', { name: 'Chart settings and drawings' }).click()
  await expect(chart.locator('.drawing-row').getByText(/^Buy [\d.]+$/)).toHaveCount(0)
  await ticket.getByRole('button', { name: 'Emergency stop' }).click()
  await expect(page.getByRole('button', { name: 'Research mode', exact: true })).toBeVisible()
  expect(errors).toEqual([])
})

test('shows the server Demo mode across refresh and MT5 reconnect', async ({ page }) => {
  let connected = true
  await page.route('**/api/v1/status', async route => {
    const response = await route.fetch()
    const status = await response.json()
    await route.fulfill({ response, json: { ...status, trading: { ...status.trading,
      mode: 'Demo', armed: connected, demo_reconnecting: !connected } } })
  })
  await openWorkspace(page)
  const demo = page.getByRole('button', { name: 'Demo mode', exact: true })
  await expect(demo).toBeVisible()
  await page.reload()
  await expect(demo).toBeVisible()
  connected = false
  await expect(page.getByRole('button', { name: 'Demo mode · Reconnecting', exact: true })).toBeVisible()
  connected = true
  await expect(demo).toBeVisible()
})

test('reviews broker trade changes before submitting the selected ticket', async ({ page }) => {
  await page.route('**/api/v1/status', async route => {
    const response = await route.fetch()
    const status = await response.json()
    await route.fulfill({ response, json: { ...status, trading: { ...status.trading, mode: 'Demo', account: '••••1234' } } })
  })
  await page.route('**/api/v1/trade/positions', route => route.fulfill({ json: [
    { ticket: '701', symbol: 'EURUSD', side: 'buy', lots: .1, entry_price: 1.15, mode: 'Demo', sl: 1.14, tp: 1.17 },
  ] }))
  await page.route('**/api/v1/trade/chart-orders', route => route.fulfill({ json: { fills: [], pending: [
    { ticket: '801', symbol: 'EURUSD', side: 'buy', label: 'Buy limit', price: 1.13, lots: .1 },
  ] } }))
  const reviews: unknown[] = []
  const sends: unknown[] = []
  await page.route('**/api/v1/trade/previews', async route => {
    const change = route.request().postDataJSON()
    reviews.push(change)
    const resolved = change.operation === 'position_levels' ? { sl: 0, tp: 1.17 } : {}
    await route.fulfill({ json: { id: 'review-' + reviews.length, mode: 'Demo', expires_at: Date.now() / 1000 + 20,
      symbol: change.symbol, side: 'buy', lots: .1, quote: { bid: null, ask: null }, change: { ...change, resolved } } })
  })
  await page.route('**/api/v1/trade/intents', async route => {
    if (route.request().method() === 'GET') return route.fulfill({ json: [] })
    expect(route.request().headers()['idempotency-key']).toBeTruthy()
    sends.push(route.request().postDataJSON())
    await route.fulfill({ status: 202, json: { id: 'queued-' + sends.length } })
  })
  await openWorkspace(page)
  await page.getByRole('link', { name: 'Orders', exact: true }).click()
  await page.getByRole('button', { name: 'Edit SL/TP' }).click()
  await page.getByLabel('Stop loss', { exact: true }).fill('')
  await page.getByRole('button', { name: 'Review changes' }).click()
  const approval = page.getByRole('region', { name: 'Order preview' })
  await expect(approval.getByText('701', { exact: true })).toBeVisible()
  await expect(approval.getByText('None', { exact: true })).toBeVisible()
  expect(sends).toHaveLength(0)
  await approval.getByRole('button', { name: 'Confirm changes' }).click()
  await page.getByRole('button', { name: 'Cancel order', exact: true }).click()
  await page.getByRole('button', { name: 'Review cancellation' }).click()
  await expect(approval.getByText('801', { exact: true })).toBeVisible()
  await approval.getByRole('button', { name: 'Confirm cancellation' }).click()
  await expect.poll(() => sends).toEqual([{ preview_id: 'review-1' }, { preview_id: 'review-2' }])
  expect(reviews).toEqual([
    { operation: 'position_levels', symbol: 'EURUSD', ticket: '701', sl: null },
    { operation: 'pending_cancel', symbol: 'EURUSD', ticket: '801' },
  ])
  await page.unrouteAll({ behavior: 'ignoreErrors' })
})

test('compares two saved-snapshot runs and measures four-chart pagination', async ({ page, browser }, info) => {
  await openWorkspace(page)
  await setLayout(page, 4)
  for (const [index, symbol] of fixtures.entries()) {
    await charts(page).nth(index).getByLabel('Chart symbol').selectOption(symbol)
    await charts(page).nth(index).getByLabel('Timeframe').selectOption('H1')
  }
  await expect(page.getByText(/[1-9][\d,]* bars loaded/)).toHaveCount(4)
  await expect.poll(async () => (await (await page.request.get('/api/v1/status')).json()).channels).toBe(4)

  const session = await page.context().newCDPSession(page)
  await session.send('Performance.enable')
  const metrics = await page.evaluate(async ({ fixtures }) => {
    const { csrf } = await (await fetch('/api/v1/session')).json()
    const local = async (path: string, data?: object) => {
      const response = await fetch('/api/v1' + path, data ? {
        method: 'POST', body: JSON.stringify(data),
        headers: { 'Content-Type': 'application/json', 'X-CSRF-Token': csrf },
      } : undefined)
      const result = await response.json()
      if (!response.ok) throw new Error(`${path}: ${result.code} ${result.message}`)
      return result
    }
    const initial = await Promise.all(fixtures.map(async symbol => {
      const result = await local(`/bars?symbol=${symbol}&timeframe=H1&limit=600`)
      return { symbol, cursor: result.next_cursor }
    }))
    const scripts = await local('/scripts')
    const revision_id = scripts.find((item: { id: string }) => item.id === 'ema-cross')?.latest_revision
    if (!revision_id) throw new Error('The service did not seed its EMA Crossover revision')
    const snapshot = await local('/snapshots', { symbol: 'EURUSD', timeframe: 'M1', limit: 8_000, warmup: 120, model: 'ohlc' })
    const jobs = await Promise.all([9, 12].map(fast => local('/backtests', {
      snapshot_id: snapshot.id, revision_id, model: 'ohlc', parameters: { fast, slow: 21 },
    })))
    const times: number[] = []
    const pages: number[] = []
    let inFlightBatches = 0
    for (let i = 0; i < 8; i++) {
      const state = await local('/backtests')
      if (state.some((run: { id: string; status: string }) => jobs.some(job => job.id === run.id) &&
          ['queued', 'running'].includes(run.status))) ++inFlightBatches
      const batch = await Promise.all(initial.map(async item => {
        const query = new URLSearchParams({ symbol: item.symbol, timeframe: 'H1', limit: '600', cursor: String(item.cursor) })
        const start = performance.now()
        const body = await local('/bars?' + query)
        item.cursor = body.next_cursor
        return { ms: performance.now() - start, count: body.bars.length }
      }))
      times.push(...batch.map(item => item.ms))
      pages.push(...batch.map(item => item.count))
    }
    const status = await local('/status')
    const latency = times.sort((a, b) => a - b)
    const percentile = (p: number) => latency[Math.ceil(latency.length * p) - 1]
    return { p50Ms: percentile(.5), p95Ms: percentile(.95), samples: latency.length,
      pages, source: status.source, channels: status.channels, pollIntervalSec: status.poll_interval,
      backtestBars: snapshot.bar_count, snapshotId: snapshot.id, runIds: jobs.map(job => job.id as string), inFlightBatches }
  }, { fixtures })
  const browserMetrics = (await session.send('Performance.getMetrics')).metrics
  const notes = { ...metrics, browser: browser.version(), cpu: cpus()[0]?.model,
    logicalCpus: cpus().length, totalMemoryGiB: totalmem() / 2 ** 30,
    heapMiB: (browserMetrics.find(item => item.name === 'JSHeapUsedSize')?.value ?? 0) / 2 ** 20,
  }
  await info.attach('four-chart-fixture-perf', { body: JSON.stringify(notes, null, 2), contentType: 'application/json' })
  console.log(`Four-chart fixture · ${metrics.samples} pages × 600 bars · p95 ${metrics.p95Ms.toFixed(1)} ms · JS heap ${notes.heapMiB.toFixed(1)} MiB · ${metrics.inFlightBatches}/8 batches started while backtests were active`)
  expect(metrics.source).toBe('fixture')
  expect(metrics.channels).toBe(4)
  expect(metrics.pages).toEqual(Array(32).fill(600))
  const result = async () => Promise.all(metrics.runIds.map(async id => (await (await page.request.get('/api/v1/backtests/' + id)).json())))
  await expect.poll(async () => (await result()).map(run => run.status), { timeout: 30_000 })
    .toEqual(['completed', 'completed'])
  const runs = await result()
  expect(runs.map(run => run.snapshot_id)).toEqual([metrics.snapshotId, metrics.snapshotId])
  expect(runs.map(run => run.result.metadata.settings.parameters.fast)).toEqual([9, 12])
  await page.getByRole('link', { name: 'Backtests', exact: true }).click()
  await expect(charts(page)).toHaveCount(0)
  const report = page.getByRole('region', { name: 'Backtest workspace' })
  await report.getByRole('combobox', { name: 'Results', exact: true }).selectOption(metrics.runIds[0])
  await report.getByRole('combobox', { name: 'Compare with', exact: true }).selectOption(metrics.runIds[1])
  await expect(report.locator('.research-legend span')).toHaveCount(2)
  await expect(report.locator('[aria-label="Equity and drawdown over time"] canvas').first()).toBeVisible()
  const downloading = page.waitForEvent('download')
  await report.getByRole('link', { name: 'CSV', exact: true }).click()
  expect((await downloading).suggestedFilename()).toMatch(/\.csv$/)
  await report.getByRole('button', { name: /^Focus trade \d+ entry$/ }).first().click()
  await expect(page.getByRole('slider', { name: 'Replay position' })).toBeVisible()
})

test('Confluence defaults to V3 and runs V4 only when selected', async ({ page }) => {
  await openWorkspace(page)
  await page.getByRole('link', { name: 'Backtests', exact: true }).click()
  const report = page.getByRole('region', { name: 'Backtest workspace' })
  await report.getByRole('combobox', { name: 'Strategy', exact: true }).selectOption('xauusd-m15-strategy')
  const version = report.getByLabel('Combined entry version')
  await expect(version).toHaveValue('V3')
  await report.getByLabel('Strategy variant').selectOption('false')
  await expect(version).toHaveCount(0)
  await report.getByLabel('Strategy variant').selectOption('true')
  await version.selectOption('V4')
  const created = page.waitForResponse(r => r.url().endsWith('/api/v1/backtests') && r.request().method() === 'POST')
  await report.getByRole('button', { name: 'Run backtest' }).click()
  const job = await (await created).json()
  await expect.poll(async () => (await (await page.request.get('/api/v1/backtests/' + job.id)).json()).status)
    .toBe('completed')
  await expect(report.getByRole('combobox', { name: 'Results', exact: true }).locator('option:checked'))
    .toContainText('Confluence V4')
})

test('runs a parameter grid through reload and opens a heatmap result', async ({ page }) => {
  await openWorkspace(page)
  await page.getByRole('link', { name: 'Backtests', exact: true }).click()
  await page.getByText('Parameter sweep', { exact: true }).click()
  await page.getByLabel('X axis values').selectOption('2')
  await page.getByLabel('Y axis values').selectOption('2')
  const created = page.waitForResponse(response => response.url().endsWith('/api/v1/sweeps') &&
    response.request().method() === 'POST' && response.status() === 202)
  await page.getByRole('button', { name: 'Run sweep', exact: true }).click()
  const study = await (await created).json()
  await page.reload()
  await expect(page.getByRole('heading', { name: 'Backtests', exact: true })).toBeVisible()
  const results = page.getByRole('region', { name: 'Parameter sweep results' })
  await expect(results.getByRole('combobox')).toHaveValue(study.id)
  const cells = results.getByRole('button', { name: /^Open .*return/ })
  await expect(cells).toHaveCount(4, { timeout: 30_000 })
  await cells.first().click()
  await expect(page.locator('[aria-label="Equity and drawdown over time"] canvas').first()).toBeVisible()
});


test('fills the Market viewport by default, resizes the chart, and exits chart focus', async ({ page }) => {
  await page.setViewportSize({ width: 1440, height: 820 })
  await openWorkspace(page)
  await setLayout(page, 1)
  const sidebar = page.getByRole('complementary', { name: 'Workspace sidebar' })
  const showSidebar = page.getByRole('button', { name: 'Show sidebar', exact: true })
  await expect(showSidebar).toHaveAttribute('aria-expanded', 'false')
  await expect(sidebar).toBeHidden()
  await expect.poll(async () => {
    const box = (await charts(page).first().boundingBox())!
    return Math.round(box.y + box.height)
  }).toBe(820)
  expect((await charts(page).first().locator('.chart-toolbar').boundingBox())!.height).toBeLessThanOrEqual(40)
  const canvas = charts(page).first().locator('.chart-canvas')
  const plotHeight = async () => Math.round((await canvas.boundingBox())!.height)
  const inc = page.getByRole('button', { name: 'Increase chart height' })
  const dec = page.getByRole('button', { name: 'Decrease chart height' })
  const initial = await plotHeight()
  await inc.press('Enter')
  await expect.poll(plotHeight).toBe(initial + 64)
  await dec.click()
  await expect.poll(plotHeight).toBe(initial)

  const grip = page.locator('.chart-resize-grip')
  await grip.scrollIntoViewIfNeeded()
  const { x, y, width, height } = (await grip.boundingBox())!
  const gridHeight = await page.locator('.workspace-chart-area .charts').evaluate(grid => grid.clientHeight)
  const savedHeight = page.waitForResponse(response => response.url().endsWith('/api/v1/workspace') &&
    response.request().method() === 'PUT' && response.ok() &&
    response.request().postDataJSON().document.chartHeights?.[1] === gridHeight - 48)
  await page.mouse.move(x + width / 2, y + height / 2)
  await page.mouse.down()
  await page.mouse.move(x + width / 2, y + height / 2 - 48, { steps: 4 })
  await page.mouse.up()
  await savedHeight
  await expect.poll(plotHeight).toBe(initial - 48)
  await page.reload()
  await expect.poll(plotHeight).toBe(initial - 48)
  await expect(canvas.locator('canvas').first()).toBeVisible()

  await expect(sidebar).toBeHidden()
  await showSidebar.click()
  await expect(sidebar).toBeVisible()
  await charts(page).first().getByRole('button', { name: 'Maximize chart' }).click()
  await expect(sidebar).toBeHidden()
  await page.keyboard.press('Escape')
  await expect(sidebar).toBeVisible()
  await charts(page).first().getByRole('button', { name: 'Reset view', exact: true }).click()
  await expect.poll(plotHeight).toBe(initial)

  await page.setViewportSize({ width: 1440, height: 1440 })
  await expect.poll(plotHeight).toBe(initial + 620)
  await inc.press('Enter')
  await expect.poll(plotHeight).toBe(initial + 620 + 64)
  await page.getByRole('button', { name: 'Layout', exact: true }).click()
  await page.getByRole('button', { name: 'Reset chart height' }).click()
  await expect.poll(plotHeight).toBe(initial + 620)
})

test('keeps dashboard navigation and chart controls usable at narrow widths', async ({ page }) => {
  await page.emulateMedia({ reducedMotion: 'reduce' })
  await page.setViewportSize({ width: 375, height: 820 })
  await openWorkspace(page)
  await setLayout(page, 1)
  await expect(charts(page).first().getByText('CancelledError', { exact: true })).toHaveCount(0)
  const skip = page.getByRole('link', { name: 'Skip to main content' })
  await skip.focus()
  await skip.press('Enter')
  await expect(page.locator('#market-workspace')).toBeFocused()

  const layout = page.getByRole('button', { name: 'Layout', exact: true })
  await layout.click()
  await page.getByRole('button', { name: 'Layout 1 chart', exact: true }).focus()
  await page.keyboard.press('Escape')
  await expect(layout).toBeFocused()
  await expect(layout).toHaveAttribute('aria-expanded', 'false')

  const panels = page.getByRole('navigation', { name: 'Pages' })
  await expect(panels.getByRole('link', { name: 'Deploy', exact: true })).toHaveCount(0)
  await panels.getByRole('link', { name: 'Signals', exact: true }).click()
  await expect(page).toHaveURL(/\/signals$/)
  await expect(page.getByRole('heading', { name: 'Signals', exact: true })).toBeVisible()
  await expect(charts(page)).toHaveCount(0)
  const mode = page.getByRole('button', { name: 'Research mode', exact: true })
  await mode.press('Enter')
  const modeDialog = page.getByRole('dialog', { name: 'Execution mode' })
  await expect(modeDialog.getByRole('radio', { name: /^Live/ })).toBeDisabled()
  await page.keyboard.press('Escape')
  await expect(mode).toBeFocused()
  await mode.click()
  await modeDialog.getByRole('radio', { name: /^Paper/ }).check()
  await modeDialog.getByRole('button', { name: 'Use Paper mode' }).click()
  await expect(page.getByRole('button', { name: 'Paper mode', exact: true })).toBeVisible()
  await expect(page.getByRole('heading', { name: 'Signals', exact: true })).toBeVisible()
  await page.reload()
  const paper = page.getByRole('button', { name: 'Paper mode', exact: true })
  await paper.click()
  await modeDialog.getByRole('radio', { name: /^Research/ }).check()
  await modeDialog.getByRole('button', { name: 'Use Research mode' }).click()
  await expect(mode).toBeVisible()
  await panels.getByRole('link', { name: 'Editor', exact: true }).click()
  await expect(page.getByRole('region', { name: 'Script editor', exact: true })).toBeVisible()
  await expect(panels.getByRole('link', { name: 'Editor', exact: true })).toHaveAttribute('aria-current', 'page')
  await page.goBack()
  await expect(panels.getByRole('link', { name: 'Signals', exact: true })).toHaveAttribute('aria-current', 'page')
  await panels.getByRole('link', { name: 'Overview', exact: true }).click()
  for (const viewport of [{ width: 375, height: 820 }, { width: 844, height: 390 }]) {
    await page.setViewportSize(viewport)
    await expect.poll(() => page.evaluate(() => document.documentElement.scrollWidth)).toBe(viewport.width)
    await expect(charts(page).first().getByLabel('Chart symbol')).toBeVisible()
  }
})


test('adds the three Pine scripts to the existing chart and saves their settings', async ({ page }) => {
  const errors: string[] = []
  page.on('pageerror', error => errors.push(error.message))
  await page.addInitScript(() => {
    const original = CanvasRenderingContext2D.prototype.fillText
    CanvasRenderingContext2D.prototype.fillText = function (text, x, y, ...rest: [number?]) {
      if (text === 'XAUUSD Pro v3') document.body.dataset.pineDashboard = 'painted'
      original.call(this, text, x, y, ...rest)
    }
  })
  await openWorkspace(page)
  await setLayout(page, 1)
  const chart = charts(page).first()
  await chart.getByLabel('Chart symbol').selectOption('XAUUSD')
  await chart.getByLabel('Timeframe').selectOption('M5')
  const smart = 'XAUUSD Pro v3.0 - Smart Zones'
  const levels = 'Support and Resistance Levels with Breaks [LuxAlgo]'
  await page.getByRole('button', { name: 'Indicators', exact: true }).click()
  const picker = page.getByRole('dialog', { name: 'Indicators' })
  for (const title of [smart, 'SR Strategy', levels])
    await picker.getByRole('button', { name: 'Add ' + title, exact: true }).click()
  await picker.getByRole('button', { name: 'Close indicators' }).click()
  await expect(charts(page)).toHaveCount(1)

  await chart.getByRole('button', { name: smart + ' settings' }).click()
  const smartSettings = page.getByRole('dialog', { name: smart + ' settings' })
  await expect(smartSettings.locator('input, select')).toHaveCount(45)
  await smartSettings.getByLabel('Show EMAs').check()
  await smartSettings.getByLabel('Use MTF Analysis').check()
  await smartSettings.getByLabel('Higher TF (Empty=Auto)').fill('60')
  await smartSettings.getByLabel('Dashboard Style').selectOption('Professional')
  const htf = page.waitForResponse(response => response.ok() && /pine\/bars\?.*timeframe=60/.test(response.url()))
  await smartSettings.getByRole('button', { name: 'Apply settings' }).click()
  await htf
  await expect(page.locator('body')).toHaveAttribute('data-pine-dashboard', 'painted', { timeout: 20_000 })

  await chart.getByRole('button', { name: 'SR Strategy settings' }).click()
  const strategy = page.getByRole('dialog', { name: 'SR Strategy settings' })
  await expect(strategy.locator('[name^="inputs."]')).toHaveCount(45)
  await expect(strategy.getByLabel('Initial capital')).toHaveValue('10000')
  await expect(strategy.getByLabel('Commission', { exact: true })).toHaveValue('0.1')
  await strategy.getByRole('button', { name: 'Close indicator settings' }).click()

  await chart.getByRole('button', { name: levels + ' settings' }).click()
  const breakSettings = page.getByRole('dialog', { name: levels + ' settings' })
  await expect(breakSettings.locator('input')).toHaveCount(4)
  await breakSettings.getByLabel('Right Bars').fill('8')
  const saved = page.waitForResponse(response => response.ok() && response.url().endsWith('/api/v1/workspace') &&
    response.request().method() === 'PUT' && response.request().postDataJSON().document.charts[0].attachments
      .some((attachment: { parameters?: { rightBars?: number } }) => attachment.parameters?.rightBars === 8))
  await breakSettings.getByRole('button', { name: 'Apply settings' }).click()
  await saved

  await page.reload()
  await chart.getByRole('button', { name: levels + ' settings' }).click()
  await expect(breakSettings.getByLabel('Right Bars')).toHaveValue('8')
  await breakSettings.getByRole('button', { name: 'Reset defaults' }).click()
  await chart.getByRole('button', { name: levels + ' settings' }).click()
  await expect(breakSettings.getByLabel('Right Bars')).toHaveValue('15')
  await breakSettings.getByRole('button', { name: 'Close indicator settings' }).click()
  await chart.getByRole('button', { name: 'Remove ' + levels }).click()
  await expect(chart.getByRole('button', { name: levels + ' settings' })).toHaveCount(0)
  expect(errors).toEqual([])
})
