import { readFileSync } from 'node:fs'
import { join } from 'node:path'
import { pathToFileURL, fileURLToPath } from 'node:url'

const project = fileURLToPath(new URL('../../../', import.meta.url))
const packageRoot = join(project, 'web', 'node_modules', 'pinets')
const packageInfo = JSON.parse(readFileSync(join(packageRoot, 'package.json'), 'utf8'))
const { Indicator, PineTS } = await import(pathToFileURL(join(packageRoot, packageInfo.exports['.'].node.import)))
const { previewSource } = await import(pathToFileURL(join(project, 'examples', 'pine-sources.mjs')))
const source = previewSource('smart-zones', readFileSync(join(project, 'examples', 'XAUUSD Pro v3.0 - Smart Zones.pine'), 'utf8'))
const jobs = JSON.parse(readFileSync(0, 'utf8'))

function klines(rows) {
  return rows.map(bar => ({
    ...bar, quoteAssetVolume: 0, numberOfTrades: 0, takerBuyBaseAssetVolume: 0,
    takerBuyQuoteAssetVolume: 0, ignore: 0,
  }))
}

async function replay(job) {
  const run = job.request
  const indicator = new Indicator(source)
  for (const input of indicator.getInputsMeta()) {
    const key = input.varId ?? input.id
    if (Object.hasOwn(run.parameters, key)) indicator.input[key] = run.parameters[key]
  }
  const primary = klines(run.bars)
  const secondary = klines(run.secondary)
  const provider = {
    async getMarketData(_symbol, timeframe) {
      if (timeframe === '15') return primary
      if (timeframe === '60') return secondary
      throw new Error('Unexpected Smart Zones timeframe ' + timeframe)
    },
    async getSymbolInfo() {
      return {
        ticker: run.symbol, tickerid: run.symbol, main_tickerid: run.symbol, timezone: 'Etc/UTC',
        mintick: run.point, minmove: 1, pricescale: 10 ** run.digits, pointvalue: 1, volumetype: 'tick',
      }
    },
    configure() {},
  }
  const { plots } = await new PineTS(provider, run.symbol, '15', primary.length).run(indicator)
  const latest = primary.at(-1).openTime
  const value = key => plots[key]?.data.findLast(point => point.time === latest)?.value
  const keys = ['NearRes', 'NearResStr', 'NearResTop', 'NearResBot',
    'NearSup', 'NearSupStr', 'NearSupTop', 'NearSupBot', 'ATR', 'Trend', 'HTFTrend']
  const raw = Object.fromEntries(keys.map(key => [key, Number.isFinite(value(key)) ? value(key) : null]))
  const signals = []
  for (const [side, label] of [['buy', 'Long'], ['sell', 'Short']]) {
    if (!value(label + ' Signal')) continue
    const sl = value(label + 'SL')
    const tp = value(label + 'TP')
    if (![sl, tp].every(level => Number.isFinite(level) && level > 0)) {
      throw new Error('Smart Zones entry has invalid protection levels')
    }
    signals.push({ time: latest / 1000, side, sl, tp, reason: 'Smart Zones ' + label.toUpperCase() })
  }
  return { id: job.id, openTime: latest, plots: raw, signals, pine_ts: packageInfo.version }
}
for (const job of jobs) {
  try {
    process.stdout.write(JSON.stringify(await replay(job)) + '\n')
  } catch (error) {
    process.stdout.write(JSON.stringify({ id: job.id, error: String(error).slice(0, 300) }) + '\n')
  }
}
