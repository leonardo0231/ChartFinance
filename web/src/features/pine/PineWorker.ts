import { Indicator, PineTS, type ISymbolInfo, type IPineInput, type IPineProp } from 'pinets'
import { previewSource } from '../../../../examples/pine-sources.mjs'
import smartZones from '../../../../examples/XAUUSD Pro v3.0 - Smart Zones.pine?raw'
import srStrategy from '../../../../examples/SR_strategy.pine?raw'
import levels from '../../../../examples/Support and Resistance Levels with Breaks.pine?raw'
import { pineScene } from './PineScene'
import type { Kline, PineField, PineRequest, PineResponse, PineRun, PineValue } from './PineTypes'

const sources = new Map([['smart-zones', smartZones], ['sr-strategy', srStrategy], ['levels-with-breaks', levels]])
const programs = new Map<string, Indicator>()
const configured = new Map<string, { key: string; indicator: Indicator }>()
const jobs = new Set<number>()
const market = new Map<number, Map<string, {
  promise: Promise<Kline[]>; resolve: (bars: Kline[]) => void; reject: (error: Error) => void
}>>()
const send = (result: PineResponse) => self.postMessage(result)
let queue = Promise.resolve()

function program(id: string) {
  const existing = programs.get(id)
  if (existing) return existing
  const source = sources.get(id)
  if (!source) throw new Error('This Pine script is unavailable.')
  const indicator = new Indicator(previewSource(id, source))
  programs.set(id, indicator)
  return indicator
}

const tradingProperties: Record<string, string> = {
  initial_capital: 'Initial capital',
  currency: 'Base currency',
  default_qty_type: 'Order size type',
  default_qty_value: 'Order size',
  pyramiding: 'Pyramiding',
  commission_type: 'Commission type',
  commission_value: 'Commission',
  backtest_fill_limits_assumption: 'Verify price for limit orders',
  slippage: 'Slippage (ticks)',
  margin_long: 'Margin for long positions (%)',
  margin_short: 'Margin for short positions (%)',
  calc_on_order_fills: 'Recalculate after order fills',
  calc_on_every_tick: 'Recalculate on every tick',
  process_orders_on_close: 'Fill orders on bar close',
  use_bar_magnifier: 'Use bar magnifier',
  fill_orders_on_standard_ohlc: 'Fill orders using standard OHLC',
}

const scalar = (value: unknown): value is PineValue =>
  typeof value === 'string' || typeof value === 'boolean' || (typeof value === 'number' && Number.isFinite(value))

function field(spec: IPineInput | IPineProp, key: string, title: string,
  value: unknown, group?: string, step?: number): PineField {
  return {
    key, title, type: spec.type, defaultValue: scalar(value) ? value : undefined, group, step,
    min: spec.minval, max: spec.maxval, options: spec.options?.filter(scalar),
  }
}

function schema(id: string) {
  const script = program(id)
  const inputs = script.getInputsMeta().map(spec =>
    field(spec, spec.varId ?? spec.id, spec.name, spec.defval, spec.group, spec.step))
  const props = new Map(script.getPropsMeta().map(spec => [spec.name, spec]))
  const properties = script.getDeclarationType() === 'strategy' ? Object.entries(tradingProperties).flatMap(([key, title]) => {
    const spec = props.get(key)
    return spec?.mutable ? [field(spec, key, title, script.prop[key], 'Strategy properties')] : []
  }) : []
  return { inputs, properties }
}

function secondary(id: number, timeframe: string) {
  const pending = market.get(id)
  if (!pending) throw new Error('Pine calculation canceled.')
  const existing = pending.get(timeframe)
  if (existing) return existing.promise
  let resolve!: (bars: Kline[]) => void
  let reject!: (error: Error) => void
  const promise = new Promise<Kline[]>((success, failure) => { resolve = success; reject = failure })
  const request = { promise, resolve, reject }
  pending.set(timeframe, request)
  send({ kind: 'market', id, timeframe })
  return request.promise
}

const klines = (bars: Kline[]) => bars.map(bar => ({
  ...bar, quoteAssetVolume: 0, numberOfTrades: 0, takerBuyBaseAssetVolume: 0, takerBuyQuoteAssetVolume: 0, ignore: 0,
}))

async function calculate(id: number, run: PineRun) {
  if (!jobs.has(id)) return
  market.set(id, new Map())
  try {
    const script = withSettings(run.attachment)
    const info = {
      ticker: run.symbol, tickerid: run.symbol, main_tickerid: run.symbol, timezone: 'Etc/UTC',
      mintick: run.tickSize, minmove: 1, pricescale: 10 ** run.digits, pointvalue: 1, volumetype: 'tick',
    } as ISymbolInfo
    let marketError: unknown
    const pine = new PineTS({
      getMarketData: async (_symbol, timeframe) => {
        if (timeframe === run.timeframe || (run.timeframe === 'D' && timeframe === '1D')) return klines(run.bars)
        try { return klines(await secondary(id, timeframe)) }
        catch (error) { marketError ??= error; throw error }
      },
      getSymbolInfo: async () => info,
      configure: () => {},
    }, run.symbol, run.timeframe, run.bars.length)
    const result = await pine.run(script)
    if (marketError) throw marketError
    if (jobs.has(id)) send({ kind: 'done', id, scene: pineScene(result.plots, result.strategy, run.bars) })
  } catch (error) {
    if (jobs.has(id)) send({ kind: 'error', id, error: error instanceof Error ? error.message : String(error) })
  } finally {
    market.delete(id)
    jobs.delete(id)
  }
}

function withSettings({ pine_id, parameters, properties }: PineRun['attachment']) {
  const original = program(pine_id)
  if (!Object.keys(parameters ?? {}).length && !Object.keys(properties ?? {}).length) return original
  const key = JSON.stringify([parameters, properties])
  const previous = configured.get(pine_id)
  if (previous?.key === key) return previous.indicator
  const indicator = new Indicator(original.source)
  for (const spec of original.getInputsMeta()) {
    const name = spec.varId ?? spec.id
    if (parameters?.[name] !== undefined) indicator.input[name] = parameters[name]
  }
  if (original.getDeclarationType() === 'strategy') {
    for (const name of Object.keys(tradingProperties)) {
      if (properties?.[name] !== undefined) indicator.prop[name] = properties[name]
    }
  }
  configured.set(pine_id, { key, indicator })
  return indicator
}

self.addEventListener('message', ({ data }: MessageEvent<PineRequest>) => {
  switch (data.kind) {
    case 'schema':
      try { send({ kind: 'schema', id: data.id, schema: schema(data.script) }) }
      catch (error) { send({ kind: 'error', id: data.id, error: String(error) }) }
      break
    case 'run':
      jobs.add(data.id)
      queue = queue.then(() => calculate(data.id, data.run))
      break
    case 'market': {
      const reply = market.get(data.id)?.get(data.timeframe)
      if (data.error) reply?.reject(new Error(data.error))
      else reply?.resolve(data.bars ?? [])
      break
    }
    case 'cancel':
      jobs.delete(data.id)
      for (const request of market.get(data.id)?.values() ?? []) request.reject(new Error('Pine calculation canceled.'))
      market.delete(data.id)
      break
  }
})
