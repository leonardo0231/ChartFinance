import { useEffect, useRef, useState } from 'react'
import { api, message } from '../api'
import type { Bar, Drawing, Overlay, Point } from '../types'
import { currentScoredZones, scoredZoneLabel } from './IndicatorGeometry'

export const plotColors = ['#70a5ff', '#e7b65b', '#bd89ff', '#65d4df']
const shapeCodes: Record<string, number> = { triangleup: 217, triangledown: 218, diamond: 117, xcross: 251, circle: 159 }
const field = (text: string) => text.replace(/[\x00-\x1f\x7f]/g, ' ')

export function mirrorFrame(symbol: string, timeframe: string, overlay: Overlay | undefined, drawings: Drawing[], bars: Bar[]) {
  const rows: string[] = []
  const panes = new Map<string, { index: number; min: number; max: number; title: string }>()
  const byTime = new Map(bars.slice(-600).map(bar => [bar.time, bar]))
  const colors = new Map<string, string>()
  const context = document.createElement('canvas').getContext('2d')
  function color(css: string) {
    const known = colors.get(css)
    if (known) return known
    if (context) {
      context.fillStyle = '#6c66f4'
      context.fillStyle = css
    }
    const normalized = typeof context?.fillStyle === 'string' ? context.fillStyle : css
    const hex = /^#([a-f0-9]{6})/i.exec(normalized)?.[1]
    const rgb = /^rgba?\((\d+),\s*(\d+),\s*(\d+)/.exec(normalized)?.slice(1, 4)
    const value = hex ?? rgb?.map(channel => Number(channel).toString(16).padStart(2, '0')).join('') ?? '6c66f4'
    // MQL5 colors are stored as 0xBBGGRR.
    const bgr = String(parseInt(value.slice(4) + value.slice(2, 4) + value.slice(0, 2), 16))
    colors.set(css, bgr)
    return bgr
  }
  function object(key: string, pane: number, kind: string, a: Point, b: Point, css: string, width = 1, arrow = 0, label = '') {
    rows.push(['O', key + kind, pane, kind, a.time, a.value, b.time, b.value, color(css), width, arrow, field(label)].join('\t'))
  }

  for (const [index, plot] of (overlay?.plots ?? []).entries()) {
    if (plot.visible === false) continue
    const paneName = plot.target + '/' + (plot.id.includes(':') ? plot.id.split(':')[0] : '')
    let pane = panes.get(paneName)
    if (!pane && plot.target !== 'overlay' && plot.target !== 'price') {
      pane = { index: panes.size + 1, min: Infinity, max: -Infinity, title: plot.title || plot.id.split(':').at(-1)! }
      panes.set(paneName, pane)
    }
    const css = plot.color || plotColors[index % plotColors.length]
    let previous: Point | undefined
    for (const { time, value } of plot.points) {
      if (value === null) {
        if (plot.line_breaks) previous = undefined
        continue
      }
      const point = { time, value }
      const key = 'p' + index + '.' + time
      if (pane) {
        pane.min = Math.min(pane.min, value, plot.kind === 'histogram' ? 0 : value)
        pane.max = Math.max(pane.max, value, plot.kind === 'histogram' ? 0 : value)
      }
      if (plot.kind === 'histogram') object(key, pane?.index ?? 0, 'L', { time, value: 0 }, point, css, 3)
      else if (previous) object(key, pane?.index ?? 0, 'L', previous, point, css, plot.width ?? 2)
      previous = point
    }
  }

  for (const [index, drawing] of drawings.entries()) {
    const key = 'd' + index
    if (drawing.kind === 'horizontal') object(key, 0, 'H', drawing.a, drawing.a, '#e8b45d', 1, 0, 'Level')
    if (drawing.kind === 'trend' && drawing.b) object(key, 0, 'L', drawing.a, drawing.b, '#e8b45d', 2, 0, 'Trendline')
  }
  const visuals = new Map<string, NonNullable<Overlay['visuals']>[number]>()
  for (const [index, visual] of (overlay?.visuals ?? []).entries()) {
    if (visual.kind === 'zone' && visual.stats) continue
    visuals.set(visual.kind === 'zone' ? 'zone:' + visual.id + ':' + visual.start : 'visual:' + index, visual)
  }
  const lastClosed = bars.findLast(bar => bar.is_closed)?.time
  for (const zone of currentScoredZones(overlay?.visuals, lastClosed))
    visuals.set('scored:' + zone.id, { ...zone, text: scoredZoneLabel(zone.stats) })
  for (const [index, visual] of Array.from(visuals.values()).entries()) {
    const key = 'v' + index
    if (visual.kind === 'zone') object(key, 0, 'Z', { time: visual.start, value: visual.top },
      { time: visual.end, value: visual.bottom }, visual.color, 1, 0, visual.text)
    if (visual.kind === 'segment') object(key, 0, 'D', { time: visual.start, value: visual.first },
      { time: visual.end, value: visual.last }, visual.color, visual.width, 0, visual.text)
    if (visual.kind === 'shape') {
      const bar = byTime.get(visual.time)
      if (!bar) continue
      const above = visual.location === 'abovebar'
      const point = { time: visual.time, value: above ? bar.high : bar.low }
      object(key, 0, above ? 'A' : 'B', point, point, visual.color, visual.size === 'tiny' ? 1 : 2,
        shapeCodes[visual.style] ?? 159, visual.text)
    }
  }
  for (const [index, signal] of (overlay?.signals ?? []).entries()) {
    const bar = byTime.get(signal.time)
    if (!bar) continue
    const buy = signal.side.toLowerCase() === 'buy'
    const point = { time: signal.time, value: buy ? bar.low : bar.high }
    object('s' + index, 0, buy ? 'B' : 'A', point, point, buy ? '#48c9a9' : '#f17889', 2, buy ? 233 : 234,
      signal.side.toUpperCase())
  }
  for (const [index, marker] of (overlay?.markers ?? []).entries()) {
    const bar = byTime.get(marker.time)
    const value = marker.atPrice || !bar ? marker.value : bar.low + (bar.high - bar.low) / 2
    const point = { time: marker.time, value }
    object('m' + index, 0, 'A', point, point, marker.color, 1, 159, marker.text)
  }
  const header = ['CF1', field(symbol), timeframe, overlay?.provisional ? '1' : '0'].join('\t')
  const paneRows = Array.from(panes.values(), ({ index, min, max, title }) => {
    if (!Number.isFinite(min)) { min = 0; max = 1 }
    const padding = (max - min || Math.abs(max) || 1) * 0.08
    return ['P', index, min - padding, max + padding, field(title)].join('\t')
  })
  return [header, ...paneRows, ...rows.sort()].join('\n')
}

type MirrorStatus = { connected: boolean; port: number; error?: string }

export function useMt5Mirror(code: string, frame: string) {
  const [state, setState] = useState<{ code: string; status: MirrorStatus }>()
  const latest = useRef(frame)
  const publishLatest = useRef<() => void>(undefined)
  useEffect(() => {
    latest.current = frame
    publishLatest.current?.()
  }, [frame])
  useEffect(() => {
    if (!code) return
    const headers = { 'X-Mirror-Code': code }
    let stopped = false
    let current: Promise<void> | undefined
    let published = ''
    let lastSent = 0
    function publish() {
      if (current || (published === latest.current && Date.now() - lastSent < 4000)) return
      const next = latest.current
      // Send the current frame at heartbeat too so a restarted local service can recover it.
      current = api<MirrorStatus>('/mt5-mirror', 'PUT', { frame: next }, headers, { signal: AbortSignal.timeout(5000) })
        .then(status => {
          published = next
          lastSent = Date.now()
          if (!stopped) setState(old => old?.code === code && old.status.port === status.port &&
            old.status.connected === status.connected && !old.status.error ? old : { code, status })
        }).catch(error => {
          if (!stopped) setState({ code, status: { connected: false, port: 0, error: message(error) } })
        }).finally(() => {
          current = undefined
          if (!stopped && published === next && latest.current !== next) publish()
        })
    }
    const revoke = () => api('/mt5-mirror', 'DELETE', undefined, headers, { keepalive: true }).catch(() => {})
    publishLatest.current = publish
    publish()
    window.addEventListener('pagehide', revoke)
    const interval = setInterval(publish, 1000)
    return () => {
      stopped = true
      publishLatest.current = undefined
      window.removeEventListener('pagehide', revoke)
      clearInterval(interval)
      if (current) void current.then(revoke)
      else void revoke()
    }
  }, [code])
  return state?.code === code ? state.status : undefined
}
