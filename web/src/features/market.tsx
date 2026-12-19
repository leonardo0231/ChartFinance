import { createContext, useContext, useEffect, useRef, type ReactNode } from 'react'
import { useQuery, useQueryClient } from '@tanstack/react-query'
import { api, endpoint } from '../api'
import type { Bar, BarPage, Instrument } from '../types'

export const barsKey = (symbol: string, frame: string) => ['bars', symbol, frame] as const
export const getBars = (symbol: string, timeframe: string, limit = 600, cursor?: string | number) =>
  api<BarPage>(endpoint('/bars', { symbol, timeframe, limit, cursor }))

export const useSymbols = (q = '') => useQuery({
  queryKey: ['symbols', q], queryFn: () => api<Instrument[]>(endpoint('/symbols', { q })), staleTime: 60_000,
})

export function mergeBars(current: Bar[], incoming: Bar[]): Bar[] {
  if (!incoming.length) return current
  const last = current.at(-1)
  if (incoming.length === 1 && last && incoming[0].time >= last.time) {
    const next = incoming[0]
    if (next.time > last.time) return [...current, next]
    return next.revision >= last.revision ? [...current.slice(0, -1), next] : current
  }
  const byTime = new Map(current.map(bar => [bar.time, bar]))
  for (const bar of incoming) {
    if (bar.revision >= (byTime.get(bar.time)?.revision ?? -1)) byTime.set(bar.time, bar)
  }
  return Array.from(byTime.values()).sort((a, b) => a.time - b.time)
}

type Subscribe = (symbol: string, frame: string) => () => void
type Envelope = {
  type: string; stream_id: string; seq: number;
  payload?: BarPage & { symbol: string; timeframe: string; bar?: Bar }
}
const FeedContext = createContext<Subscribe>(() => () => {})

export function MarketFeed({ children }: { children: ReactNode }) {
  const client = useQueryClient()
  const socket = useRef<WebSocket | null>(null)
  const subscriptions = useRef(new Map<string, number>())
  const sent = (type: string, key: string) => {
    const [symbol, timeframe] = JSON.parse(key) as string[]
    if (socket.current?.readyState === WebSocket.OPEN)
      socket.current.send(JSON.stringify({ type, symbol, timeframe }))
  }
  const subscribe = useRef<Subscribe>((symbol, frame) => {
    const key = JSON.stringify([symbol, frame])
    const count = subscriptions.current.get(key) ?? 0
    subscriptions.current.set(key, count + 1)
    if (!count) sent('subscribe', key)
    return () => {
      const next = (subscriptions.current.get(key) ?? 1) - 1
      if (next) subscriptions.current.set(key, next)
      else {
        subscriptions.current.delete(key)
        sent('unsubscribe', key)
      }
    }
  })

  useEffect(() => {
    let stopped = false
    let reconnect: ReturnType<typeof setTimeout>
    let retry = 500
    const sequences = new Map<string, { stream: string; seq: number }>()
    function open() {
      const protocol = location.protocol === 'https:' ? 'wss:' : 'ws:'
      const ws = new WebSocket(protocol + '//' + location.host + '/api/v1/stream')
      socket.current = ws
      ws.onopen = () => {
        retry = 500
        sequences.clear()
        subscriptions.current.forEach((_, key) => sent('subscribe', key))
      }
      ws.onmessage = ({ data }) => {
        const event = JSON.parse(data) as Envelope
        const { type, payload, seq, stream_id } = event
        if (!payload?.symbol || !payload.timeframe) return
        const id = JSON.stringify([payload.symbol, payload.timeframe])
        if (!subscriptions.current.has(id)) return
        const key = barsKey(payload.symbol, payload.timeframe)
        const previous = sequences.get(id)
        if (type === 'snapshot') {
          void client.cancelQueries({ queryKey: key, exact: true })
          sequences.set(id, { stream: stream_id, seq })
          client.setQueryData<BarPage>(key, old => {
            if (!old || old.connection_key !== payload.connection_key) return payload
            const preserveEarlier = old.bars[0]?.time < payload.bars[0]?.time
            return { ...payload, next_cursor: preserveEarlier ? old.next_cursor : payload.next_cursor,
              bars: preserveEarlier ? mergeBars(old.bars.filter(bar => bar.time < payload.bars[0].time), payload.bars) : payload.bars }
          })
          return
        }
        if (!previous || previous.stream !== stream_id || seq > previous.seq + 1) {
          sequences.delete(id)
          sent('unsubscribe', id)
          sent('subscribe', id)
          return
        }
        if (seq <= previous.seq) return
        sequences.set(id, { stream: stream_id, seq })
        if (payload.bar) client.setQueryData<BarPage>(key, old => old && old.connection_key === payload.connection_key
          ? { ...old, bars: mergeBars(old.bars, [payload.bar!]), watermark: seq } : old)
      }
      ws.onerror = () => ws.close()
      ws.onclose = () => {
        if (!stopped) {
          reconnect = setTimeout(open, retry)
          retry = Math.min(8_000, retry * 2)
        }
      }
    }
    open()
    const heartbeat = setInterval(() => {
      if (socket.current?.readyState === WebSocket.OPEN) socket.current.send('{"type":"ping"}')
    }, 15_000)
    return () => {
      stopped = true
      clearInterval(heartbeat)
      clearTimeout(reconnect)
      socket.current?.close()
    }
  }, [client])
  return <FeedContext.Provider value={subscribe.current}>{children}</FeedContext.Provider>
}

export function useBars(symbol: string, frame: string, enabled = true) {
  const subscribe = useContext(FeedContext)
  useEffect(() => enabled ? subscribe(symbol, frame) : undefined, [subscribe, symbol, frame, enabled])
  return useQuery({ queryKey: barsKey(symbol, frame), queryFn: () => getBars(symbol, frame),
    staleTime: Infinity, enabled: enabled && Boolean(symbol) })
}
