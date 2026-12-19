import { useQuery } from '@tanstack/react-query'
import { api, endpoint, message } from '../../api'
import { intervalSeconds, type Bar, type ChartSettings, type Instrument } from '../../types'
import type { Kline, PineRequest, PineResponse, PineScene, PineSchema } from './PineTypes'

type Work = Extract<PineRequest, { kind: 'schema' | 'run' }>
type WorkResult = Extract<PineResponse, { kind: 'schema' | 'done' }>
type MarketData = (frame: string) => Promise<Kline[]>
type PineAnalysis = { scenes: PineScene[]; errors: string[] }
type Pending = {
  finish: (result?: WorkResult, error?: Error) => void
  market?: MarketData
}

const pending = new Map<number, Pending>()
let worker: Worker | undefined
let sequence = 0

function getWorker() {
  if (worker) return worker
  const instance = new Worker(new URL('./PineWorker.ts', import.meta.url), { type: 'module' })
  worker = instance
  instance.addEventListener('message', async ({ data }: MessageEvent<PineResponse>) => {
    const job = pending.get(data.id)
    if (!job) return
    if (data.kind === 'market' && job.market) {
      const reply: PineRequest = { kind: 'market', id: data.id, timeframe: data.timeframe }
      try { reply.bars = await job.market(data.timeframe) }
      catch (error) { reply.error = message(error) }
      if (pending.has(data.id)) instance.postMessage(reply)
    } else if (data.kind === 'error') job.finish(undefined, new Error(data.error))
    else if (data.kind !== 'market') job.finish(data)
  })
  instance.addEventListener('error', () => {
    for (const job of pending.values()) job.finish(undefined, new Error('The Pine worker could not start.'))
    instance.terminate()
    if (worker === instance) worker = undefined
  })
  return instance
}

function execute(request: Work, signal: AbortSignal, market?: MarketData): Promise<WorkResult> {
  signal.throwIfAborted()
  const instance = getWorker()
  return new Promise((resolve, reject) => {
    const { id } = request
    const abort = () => {
      instance.postMessage({ kind: 'cancel', id } satisfies PineRequest)
      finish(undefined, new DOMException('Pine calculation canceled.', 'AbortError'))
    }
    const finish = (result?: WorkResult, error?: Error) => {
      pending.delete(id)
      signal.removeEventListener('abort', abort)
      if (result) resolve(result)
      else reject(error)
    }
    pending.set(id, { finish, market })
    signal.addEventListener('abort', abort, { once: true })
    instance.postMessage(request)
  })
}

export async function pineSchema(script: string, signal: AbortSignal): Promise<PineSchema> {
  const result = await execute({ kind: 'schema', id: ++sequence, script }, signal)
  if (result.kind !== 'schema') throw new Error('Pine settings could not be loaded.')
  return result.schema
}

const candleLimit = 2_000
const pineFrame = (seconds: number) => seconds === 86400 ? 'D' : String(seconds / 60)

export function usePineIndicators(settings: ChartSettings, bars: Bar[] | undefined,
  connection: string | undefined, instrument: Instrument | undefined, enabled: boolean, snapshot?: string) {
  const attachments = settings.attachments.filter(item => 'pine_id' in item)
  const lastClosed = attachments.length ? bars?.findLastIndex(bar => bar.is_closed) ?? -1 : -1
  const first = Math.max(0, lastClosed - candleLimit + 1)
  const newest = bars?.[lastClosed]
  const period = intervalSeconds[settings.timeframe]
  const symbol = settings.symbol
  const identity = JSON.stringify([symbol, settings.timeframe, connection, attachments, instrument?.point, snapshot])
  return useQuery<PineAnalysis>({
    queryKey: ['pine-overlays', identity, bars?.[first]?.time, newest?.time, newest?.revision],
    enabled: enabled && attachments.length > 0 && lastClosed >= 0 && Boolean(period),
    retry: false,
    staleTime: Infinity,
    gcTime: 0,
    placeholderData: (previous, previousQuery) =>
      previousQuery?.queryKey[1] === identity && Number(previousQuery.queryKey[3]) <= (newest?.time ?? 0)
        ? previous : undefined,
    queryFn: async ({ signal, client }) => {
      const candles: Kline[] = bars!.slice(first, lastClosed + 1).filter(bar => bar.is_closed).map(bar => ({
        openTime: bar.time * 1000, closeTime: (bar.time + period) * 1000,
        open: bar.open, high: bar.high, low: bar.low, close: bar.close, volume: bar.real_volume || bar.tick_volume,
      }))
      const end = newest!.time + period
      const load: MarketData = async timeframe => {
        const seconds = /^\d+$/.test(timeframe) ? Number(timeframe) * 60 : /^(?:1)?D$/.test(timeframe) ? 86400 : 0
        const cutoff = seconds ? Math.floor(end / seconds) * seconds : end
        const window = end - candles[0].openTime / 1000
        const limit = seconds ? Math.min(5000, Math.max(600, Math.ceil(window / seconds) + 300)) : 600
        const page = await client.fetchQuery({
          queryKey: ['pine-bars', connection, symbol, timeframe, cutoff, limit],
          queryFn: ({ signal: requestSignal }) => api<{ bars: Kline[]; connection_key: string }>(
            endpoint('/pine/bars', { symbol, timeframe, end: cutoff, limit }), 'GET', undefined,
            undefined, { signal: requestSignal }),
          staleTime: 30_000, gcTime: 30_000, retry: false,
        })
        if (connection && page.connection_key !== connection) throw new Error('The market connection changed.')
        return page.bars
      }
      const scenes: PineScene[] = []
      const errors: string[] = []
      for (const attachment of attachments) {
        signal.throwIfAborted()
        try {
          const result = await execute({
            kind: 'run', id: ++sequence, run: {
              symbol, timeframe: pineFrame(period), bars: candles, attachment,
              digits: instrument?.digits ?? 5, tickSize: instrument?.point ?? 0.00001,
            },
          }, signal, load)
          if (result.kind === 'done') scenes.push(result.scene)
        } catch (error) {
          signal.throwIfAborted()
          errors.push(attachment.title + ' - ' + message(error))
        }
      }
      return { scenes, errors }
    },
  })
}
