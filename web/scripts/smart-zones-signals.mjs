import { readFileSync } from 'node:fs'
import { Indicator, PineTS } from 'pinets'
import { previewSource } from '../../examples/pine-sources.mjs'

const run = JSON.parse(readFileSync(0, 'utf8'))
const source = readFileSync(new URL('../../examples/XAUUSD Pro v3.0 - Smart Zones.pine', import.meta.url), 'utf8')
const indicator = new Indicator(previewSource('smart-zones', source))
for (const input of indicator.getInputsMeta()) {
  const key = input.varId ?? input.id
  if (Object.hasOwn(run.parameters, key)) indicator.input[key] = run.parameters[key]
}

const klines = bars => bars.map(bar => ({
  ...bar, quoteAssetVolume: 0, numberOfTrades: 0, takerBuyBaseAssetVolume: 0, takerBuyQuoteAssetVolume: 0, ignore: 0,
}))
const primary = klines(run.bars)
const secondary = klines(run.secondary)
const provider = {
  async getMarketData(_symbol, timeframe) {
    if (timeframe === '15') return primary
    if (timeframe === run.higher || ['D', 'W', 'M'].some(unit =>
      [unit, `1${unit}`].includes(timeframe) && [unit, `1${unit}`].includes(run.higher))) return secondary
    throw new Error(`Unexpected Smart Zones timeframe ${timeframe}`)
  },
  async getSymbolInfo() {
    return { ticker: run.symbol, tickerid: run.symbol, main_tickerid: run.symbol, timezone: 'Etc/UTC',
      mintick: run.point, minmove: 1, pricescale: 10 ** run.digits, pointvalue: 1, volumetype: 'tick' }
  },
  configure() {},
}

const { plots } = await new PineTS(provider, run.symbol, '15', primary.length).run(indicator)
const time = primary.at(-1).openTime
const value = key => plots[key]?.data.findLast(point => point.time === time)?.value
const signals = []
for (const [side, label] of [['buy', 'Long'], ['sell', 'Short']]) {
  if (!value(`${label} Signal`)) continue
  const sl = value(`${label}SL`)
  const tp = value(`${label}TP`)
  if (![sl, tp].every(level => Number.isFinite(level) && level > 0)) throw new Error('Smart Zones entry has invalid protection levels')
  signals.push({ time: time / 1000, side, sl, tp, reason: `Smart Zones ${label.toUpperCase()}` })
}
process.stdout.write(JSON.stringify(signals))
