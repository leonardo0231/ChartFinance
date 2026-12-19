import { execFileSync } from 'node:child_process'
import { join } from 'node:path'
import { fileURLToPath } from 'node:url'
import { expect, test, type WebSocketRoute } from '@playwright/test'
import type { BarPage } from '../src/types'

const root = fileURLToPath(new URL('../..', import.meta.url))
type BriefRequest = { symbol: string; timeframe: string; bar_time: number; bar_revision: number; connection_key: string;
  report_language: 'English' | 'Persian'; model?: string; include_chart?: boolean }

function launchTicket() {
  return execFileSync(process.env.CF_E2E_PYTHON!, ['-m', 'chartfinance.cli', 'ticket'], {
    cwd: root, encoding: 'utf8',
    env: { ...process.env, CF_HOME: process.env.CF_E2E_HOME!, PYTHONPATH: join(root, 'backend') },
  }).trim()
}

test('generates from a closed chart bar and keeps the timestamped brief if a refresh fails', async ({ page }) => {
  await page.setViewportSize({ width: 375, height: 780 })
  await page.clock.install()
  let socket: WebSocketRoute | undefined
  await page.routeWebSocket('**/api/v1/stream', route => { socket = route })

  const requests: BriefRequest[] = []
  const selectedModel = 'openrouter/google/gemma-4-31b-it:free'
  await page.route('**/api/v1/market-brief/models', route => route.fulfill({ json: { models: [selectedModel] } }))
  await page.route('**/api/v1/market-brief', async route => {
    const body = route.request().postDataJSON() as BriefRequest
    requests.push(body)
    if (requests.length === 2) {
      await route.fulfill({ status: 503, json: { message: 'The market brief model is unavailable.',
        correlation_id: '47d5a62e388144209eddc0847855d54d' } })
      return
    }
    const persian = body.report_language === 'Persian'
    await route.fulfill({ json: {
      instrument: body.symbol, timeframe: body.timeframe, source: 'fixture', report_language: body.report_language,
      as_of_utc: new Date((body.bar_time + 3600) * 1000).toISOString(),
      latest_closed_bar_time: body.bar_time, latest_closed_bar_revision: body.bar_revision,
      sections: persian ? {
        market_state: 'حرکت قیمت در محدوده باقی مانده است.',
        evidence: 'آخرین کندل بسته‌شده در محدوده قبلی قرار دارد.',
        what_to_watch: 'بسته‌شدن کندل H1 بالاتر از 1.09000 را دنبال کنید.',
      } : {
        market_state: 'Price is holding inside the observed range.',
        evidence: 'The last closed candle remains inside the prior range.',
        what_to_watch: 'Watch for a completed H1 close above 1.09000.',
      },
      requested_model: body.model ?? 'openrouter/particle-ai/particle-1:free', returned_model: 'test-fixture', duration_ms: 2000,
    } })
  })
  await page.goto('/#ticket=' + encodeURIComponent(launchTicket()))
  const chart = page.getByRole('region', { name: / chart$/ }).first()
  await expect(chart.getByLabel('Chart symbol')).toBeVisible()
  await chart.getByLabel('Chart symbol').selectOption('EURUSD')
  await chart.getByLabel('Timeframe').selectOption('H1')
  await expect(chart.getByText(/[1-9][\d,]* bars loaded/)).toBeVisible()
  const data = await page.evaluate(async () => await (await fetch('/api/v1/bars?symbol=EURUSD&timeframe=H1')).json()) as BarPage
  const closed = data.bars.findLast(bar => bar.is_closed)!
  expect(data.bars.at(-1)?.is_closed).toBe(false)
  await page.clock.setSystemTime(new Date((closed.time + 3630) * 1000))

  const trigger = chart.getByRole('button', { name: 'Market Brief' })
  await trigger.click()
  const dialog = page.getByRole('dialog', { name: 'Market Brief' })
  await expect(dialog.getByRole('button', { name: 'Close Market Brief' })).toBeFocused()
  expect(requests).toHaveLength(0)
  await dialog.getByRole('button', { name: 'Generate brief' }).click()
  await expect(dialog.getByRole('heading', { name: 'Market state' })).toBeVisible()
  await expect(dialog.getByRole('heading', { name: 'Evidence' })).toBeVisible()
  await expect(dialog.getByRole('heading', { name: 'What to watch' })).toBeVisible()
  expect(requests[0]).toEqual({ symbol: 'EURUSD', timeframe: 'H1', bar_time: closed.time, bar_revision: closed.revision,
    report_language: 'English', connection_key: data.connection_key })
  await expect(dialog.getByText(/Synthetic feed/)).toBeVisible()
  await expect(dialog.getByText('Stale brief')).toHaveCount(0)
  const asOf = dialog.getByRole('article').locator('time')
  const originalTimestamp = await asOf.getAttribute('datetime')

  await expect.poll(() => Boolean(socket)).toBe(true)
  const streamId = 'test-market-brief'
  socket!.send(JSON.stringify({ type: 'snapshot', stream_id: streamId, seq: 0,
    payload: { ...data, symbol: 'EURUSD', timeframe: 'H1', stream_id: streamId } }))
  socket!.send(JSON.stringify({ type: 'bar.corrected', stream_id: streamId, seq: 1, payload: {
    symbol: 'EURUSD', timeframe: 'H1', connection_key: data.connection_key, bar: { ...closed, revision: closed.revision + 1 },
  } }))
  await expect(dialog.getByText('Stale brief')).toBeVisible()
  await dialog.getByRole('button', { name: 'Refresh brief' }).click()
  await expect(dialog.getByRole('alert')).toHaveText('The market brief model is unavailable.')
  await expect(dialog.getByText('47d5a62e388144209eddc0847855d54d', { exact: true })).toBeVisible()
  expect(requests[1].bar_revision).toBe(closed.revision + 1)
  await expect(asOf).toHaveAttribute('datetime', originalTimestamp!)
  await expect(dialog.getByText('Stale brief')).toBeVisible()

  await dialog.getByLabel('Report language').selectOption('Persian')
  await dialog.getByRole('combobox', { name: /^Model/ }).selectOption(selectedModel)
  await expect(dialog.getByRole('article')).toHaveCount(0)
  await dialog.getByRole('button', { name: 'Generate brief' }).click()
  await expect(dialog.getByRole('heading', { name: 'وضعیت بازار' })).toBeVisible()
  await expect(dialog.locator('[lang=fa][dir=rtl]')).toBeVisible()
  expect(requests[2].report_language).toBe('Persian')
  expect(requests[2].model).toBe(selectedModel)
  await dialog.getByText('Model details').click()
  await expect(dialog.getByText('test-fixture')).toBeVisible()
  await expect(dialog).toBeInViewport()
  expect(await dialog.evaluate(element => element.scrollWidth <= element.clientWidth)).toBe(true)
  await expect(dialog.getByText('Stale brief')).toHaveCount(0)
  await page.clock.fastForward(3_600_000)
  await expect(dialog.getByText('Stale brief')).toBeVisible()

  await page.keyboard.press('Escape')
  await expect(dialog).toHaveCount(0)
  await expect(trigger).toBeFocused()
  await chart.getByLabel('Chart symbol').selectOption('GBPUSD')
  await trigger.click()
  await expect(dialog.getByText('GBPUSD', { exact: true })).toBeVisible()
  await expect(dialog.getByRole('article')).toHaveCount(0)
})

test('filters gateway models and displays notes on a frozen Analysis chart', async ({ page }) => {
  await page.setViewportSize({ width: 390, height: 840 })
  const models = ['provider/vision:free', 'local/text']
  await page.route('**/api/v1/market-brief/models', route => route.fulfill({ json: { models, details: [
    { id: models[0], provider: 'provider', capabilities: ['vision'], context_tokens: 128000,
      output_tokens: 8192, availability: 'responded', rate_limited_recently: true, free_label: true },
    { id: models[1], provider: 'local', capabilities: ['reasoning'], context_tokens: null,
      output_tokens: null, availability: 'responded', rate_limited_recently: false, free_label: false },
  ] } }))
  let captured: BriefRequest | undefined
  await page.route('**/api/v1/market-brief', async route => {
    const body = route.request().postDataJSON() as BriefRequest
    captured = body
    const bars = [7200, 3600, 0].map(delta => ({ time: body.bar_time - delta, open: 1.08, high: 1.1, low: 1.06, close: 1.09 }))
    await route.fulfill({ json: {
      instrument: body.symbol, timeframe: body.timeframe, source: 'fixture', report_language: body.report_language,
      as_of_utc: new Date((body.bar_time + 3600) * 1000).toISOString(), latest_closed_bar_time: body.bar_time,
      latest_closed_bar_revision: body.bar_revision, requested_model: null, returned_model: null, duration_ms: null,
      model_error: 'The selected model was rate-limited.',
      sections: { market_state: 'The market is inside its range.', evidence: 'The snapshot closed at 1.09.',
        what_to_watch: 'Watch for a completed candle above 1.1.' },
      chart: { bars, annotations: [
        { id: 'close', time: body.bar_time, price: 1.09, label: 'Snapshot close', note: 'The snapshot closed at 1.09.' },
        { id: 'upper', time: null, price: 1.1, label: 'Prior range high', note: 'Watch for a completed candle above 1.1.' },
      ] },
    } })
  })
  await page.goto('/#ticket=' + encodeURIComponent(launchTicket()))
  await page.getByRole('navigation', { name: 'Pages' }).getByRole('link', { name: 'Analysis' }).click()
  await expect(page.getByRole('heading', { name: 'Analysis', exact: true })).toBeVisible()
  await page.getByRole('combobox', { name: /^Utility/ }).selectOption('vision')
  await page.getByRole('combobox', { name: /^Limits/ }).selectOption('rate')
  await expect(page.getByText('1 of 2')).toBeVisible()
  await page.getByRole('combobox', { name: /^Model/ }).selectOption(models[0])
  await expect(page.getByText(/128,000 context tokens/)).toBeVisible()
  await page.getByRole('button', { name: 'Capture analysis' }).click()
  const chart = page.getByRole('figure', { name: /annotated chart/ })
  await expect(chart.getByText('The snapshot closed at 1.09.')).toBeVisible()
  await expect(chart.locator('canvas').first()).toBeVisible()
  expect(captured).toMatchObject({ model: models[0], include_chart: true })
  await chart.getByRole('button', { name: /Prior range high/ }).click()
  await expect(chart.getByText('Watch for a completed candle above 1.1.')).toBeVisible()
  await expect(page.getByRole('article', { name: 'Written analysis' }).getByText(/Chart-derived brief/)).toBeVisible()
  expect(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth)).toBe(true)
})
