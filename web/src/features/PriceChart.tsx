import { useEffect, useMemo, useRef, useState } from 'react'
import { useQuery, useQueryClient } from '@tanstack/react-query'
import {
  AreaSeries, BarSeries, BaselineSeries, CandlestickSeries, ColorType, CrosshairMode, HistogramSeries, LineSeries,
  LineStyle, PriceScaleMode, createChart, createSeriesMarkers,
  type IChartApi, type ISeriesApi, type IPriceLine, type ISeriesMarkersPluginApi, type LogicalRange, type MouseEventParams,
  type SeriesMarker, type SeriesType, type Time, type UTCTimestamp,
} from 'lightweight-charts'
import { CandlestickChart, ChartNoAxesCombined, ChevronDown, Crosshair, Maximize, Minimize, Monitor, MoveRight, Minus, SlidersHorizontal, Trash2, Lock, Unlock, X } from 'lucide-react'
import { message } from '../api'
import { signalExit, useChartAnalysis, visibleSignalShapes } from './ChartAnalysis'
import { currentScoredZones, indicatorGeometry, lineWithGaps, zoneName, zoneProbability, type ScoredZone } from './IndicatorGeometry'
import { MarketBrief } from './MarketBrief'
import { mirrorFrame, plotColors, useMt5Mirror } from './Mt5Mirror'
import { barsKey, getBars, mergeBars, useBars } from './market'
import { usePineIndicators } from './pine/PineClient'
import { pineGeometry } from './pine/PineGeometry'
import { PineSettings } from './pine/PineSettings'
import type { PineAttachment } from './pine/PineTypes'
import { chartTypes, intervals, intervalSeconds, signed, stamp, type Bar, type BarPage, type ChartOrders, type ChartSettings, type DraftPreview, type Instrument, type Overlay, type Plot, type Point, type TradePosition } from '../types'

const chartTheme = import.meta.env.MODE === 'mobile' ? {
  up: '#73e3be', down: '#f89aab', axis: '#334d55', grid: '#1a323a',
  paper: '#0b1c25', ink: '#a8c7c9', crosshair: '#6c9298', crosshairLabel: '#29474f',
  line: '#8cbcff', areaTop: '#669ee860', areaBottom: '#669ee810',
} : {
  up: '#087f71', down: '#c33d58', axis: '#ccd8e1', grid: '#e7edf2',
  paper: '#f8fafc', ink: '#405467', crosshair: '#8497a8', crosshairLabel: '#284153',
  line: '#315fa4', areaTop: '#4a7bd46b', areaBottom: '#4a7bd411',
}
const { up, down, axis, grid } = chartTheme
const chartRanges = [
  { label: '1D', days: 1 }, { label: '5D', days: 5 }, { label: '1M', days: 30 },
  { label: '3M', days: 90 }, { label: '1Y', days: 365 },
]
const colors = plotColors
const catalog = { Candles: CandlestickSeries, Bars: BarSeries, Line: LineSeries, Area: AreaSeries, Baseline: BaselineSeries, 'Heikin-Ashi': CandlestickSeries }
const utc = (value: number) => value as UTCTimestamp

function findBar(bars: Bar[], time: number | null) {
  if (time === null) return undefined
  let lo = 0, hi = bars.length - 1
  while (lo <= hi) {
    const mid = (lo + hi) >>> 1
    const bar = bars[mid]
    if (bar.time === time) return bar
    if (bar.time < time) lo = mid + 1
    else hi = mid - 1
  }
  return undefined
}

function orderBar(bars: Bar[], time: number, period: number) {
  let lo = 0, hi = bars.length
  while (lo < hi) {
    const mid = (lo + hi) >>> 1
    if (bars[mid].time <= time) lo = mid + 1
    else hi = mid
  }
  const bar = bars[lo - 1]
  return bar && time < bar.time + period ? bar : undefined
}

type View = { from: Time; to: Time }
export function chartLink() {
  const sinks = new Map<string, (time: number | null, view?: View) => void>()
  return {
    register(id: string, callback: (time: number | null, view?: View) => void) {
      sinks.set(id, callback)
      return () => { sinks.delete(id) }
    },
    send(id: string, time: number | null, view?: View) {
      sinks.forEach((sink, key) => { if (id !== key) sink(time, view) })
    },
  }
}

type Props = {
  settings: ChartSettings; instruments: Instrument[]; active: boolean; compact: boolean; maximized: boolean;
  select: () => void; toggleMaximize?: () => void; resetChartHeight?: () => void;
  change: (update: Partial<ChartSettings>) => void;
  link: ReturnType<typeof chartLink>; sync: boolean; syncTime: boolean; replay?: Bar[]; snapshotId?: string;
  replayConnection?: string; overlay?: Overlay;
  clearPreview?: () => void; draft?: DraftPreview;
  mirrorCode?: string; changeMirrorCode?: (code: string) => void; toggleMirror?: () => void; hidden?: boolean;
  focusTime?: number; tradingMode: string; positions?: TradePosition[]; chartOrders?: ChartOrders;
}

function fitRecentBars(chart: IChartApi, bars: Bar[]) {
  const last = bars.at(-1)
  if (!last) return
  const scale = chart.timeScale()
  const end = scale.timeToIndex(utc(last.time))
  if (end === null) return
  const count = Math.max(24, Math.min(240, Math.floor((scale.width() || 880) / 5.5)))
  const first = bars[Math.max(0, bars.length - count)]
  const start = scale.timeToIndex(utc(first.time))
  if (start !== null) scale.setVisibleLogicalRange({ from: start, to: end + 7 })
}

function candles(bars: Bar[], type: ChartSettings['type']) {
  if (type === 'Line' || type === 'Area' || type === 'Baseline') return bars.map(item => ({ time: utc(item.time), value: item.close }))
  if (type !== 'Heikin-Ashi') return bars.map(item => ({ ...item, time: utc(item.time) }))
  let lastOpen = bars[0]?.open ?? 0
  let lastClose = bars[0]?.close ?? 0
  return bars.map(item => {
    const close = (item.open + item.high + item.low + item.close) / 4
    const open = (lastOpen + lastClose) / 2
    lastOpen = open
    lastClose = close
    return { time: utc(item.time), open, close, high: Math.max(item.high, open, close), low: Math.min(item.low, open, close) }
  })
}
const volumePoint = (bar: Bar) => ({
  time: utc(bar.time), value: bar.tick_volume,
  color: bar.close >= bar.open ? 'rgba(8,127,113,.24)' : 'rgba(195,61,88,.24)',
})

function ZoneProbabilities({ zones, timeframe, digits }: { zones: ScoredZone[]; timeframe: string; digits: number }) {
  return <details className="chart-zone-details">
    <summary>Zone probabilities <span>{zones.length}</span></summary>
    {zones.length ? <ul className="chart-zone-list" aria-label="Active support and resistance zones">
      {zones.map(zone => {
        const { stats } = zone
        return <li key={zone.id} className={'chart-zone-item ' + stats.side}>
          <div><strong>{zoneName(stats)}</strong>
            <span className="mono">{zone.bottom.toFixed(digits)}–{zone.top.toFixed(digits)}</span></div>
          <dl aria-label={`Outcomes within ${stats.horizon} ${timeframe} bars of a touch`}>
            <div><dt>Bounce</dt><dd>{zoneProbability(stats.bounce)}</dd></div>
            <div><dt>Break</dt><dd>{zoneProbability(stats.break)}</dd></div>
            <div><dt>Unresolved</dt><dd>{zoneProbability(stats.unresolved)}</dd></div>
          </dl>
          <p>{stats.touches} historical {stats.touches === 1 ? 'touch' : 'touches'} · {stats.horizon} {timeframe} bars</p>
          <p>{stats.samples} model samples · {stats.scope === 'zone' ? 'This zone' : 'Pooled ' + stats.side}
            {stats.bounce === null && ' · Needs history'}</p>
        </li>
      })}
    </ul> : <p className="chart-zone-empty">No active zones.</p>}
  </details>
}

export function PriceChart(props: Props) {
  const { settings: s, instruments, change, link, active, replay } = props
  const live = useBars(s.symbol, s.timeframe, !replay)
  const query = useQueryClient()
  const bars = replay ?? live.data?.bars
  const instrument = instruments.find(item => item.symbol === s.symbol)
  const digits = instrument?.digits ?? 5
  const mirrorCode = props.mirrorCode ?? ''
  const liveDraft = mirrorCode ? props.draft : undefined
  const layer = useChartAnalysis(s, replay ? undefined : live.data, props.snapshotId, !!mirrorCode, liveDraft)
  const pine = usePineIndicators(s, bars, replay ? props.replayConnection : live.data?.connection_key,
    instrument, !props.hidden, props.snapshotId)
  const [pineSettingsId, setPineSettingsId] = useState<string>()
  const pineSettings = s.attachments.find((item): item is PineAttachment => 'pine_id' in item && item.id === pineSettingsId)
  const comparison = useQuery({
    queryKey: ['comparison', s.compare, s.timeframe], queryFn: () => getBars(s.compare!, s.timeframe, 600),
    enabled: Boolean(s.compare) && !replay, refetchInterval: 20_000,
  })
  const host = useRef<HTMLDivElement>(null)
  const toolsButton = useRef<HTMLButtonElement>(null)
  const paneSizes = useRef(new Map<string, number>())
  const plotSeries = useRef<Array<ISeriesApi<'Line'> | ISeriesApi<'Histogram'>>>([])
  const handle = useRef<{ chart: IChartApi; price: ISeriesApi<SeriesType>; volume: ISeriesApi<'Histogram'>;
    markers: ISeriesMarkersPluginApi<Time> } | null>(null)
  const values = useRef<Bar[]>([])
  const applied = useRef<Bar[]>([])
  const current = useRef(props)
  current.current = props
  values.current = bars ?? []
  const previousInstrument = useRef('')
  const request = useRef(false)
  const seenCursor = useRef<string | number | null>(null)
  const fit = useRef(true)
  const suppress = useRef(false)
  const firstPoint = useRef<Point | null>(null)
  const editId = useRef<string | null>(null)
  const drawMode = useRef<'horizontal' | 'trend' | null>(null)
  const [drawing, setDrawing] = useState<string | null>(null)
  const [hoverTime, setHoverTime] = useState<number | null>(null)
  const [loadError, setLoadError] = useState('')
  const [tool, setTool] = useState(false)
  const [viewReady, setViewReady] = useState(false)
  const symbolFrame = s.symbol + '/' + s.timeframe
  const state = useRef({ key: symbolFrame, live })
  state.current = { key: symbolFrame, live }

  useEffect(() => {
    if (!host.current) return
    const chart = createChart(host.current, {
      autoSize: true,
      layout: { attributionLogo: false, background: { type: ColorType.Solid, color: chartTheme.paper }, textColor: chartTheme.ink,
        fontFamily: '"Segoe UI", Arial, sans-serif', fontSize: 12, panes: {
          separatorColor: axis, separatorHoverColor: '#9daebb', enableResize: true,
        } },
      grid: { vertLines: { color: grid }, horzLines: { color: grid } },
      rightPriceScale: { borderColor: axis, minimumWidth: 70, scaleMargins: { top: .08, bottom: .14 } },
      leftPriceScale: { borderColor: axis, visible: false },
      timeScale: { borderColor: axis, timeVisible: true, secondsVisible: false, rightOffset: 8, barSpacing: 6 },
      crosshair: { mode: CrosshairMode.Normal, vertLine: { color: chartTheme.crosshair, labelBackgroundColor: chartTheme.crosshairLabel },
        horzLine: { color: chartTheme.crosshair, labelBackgroundColor: chartTheme.crosshairLabel } },
    })
    const price = chart.addSeries(catalog[s.type], {
      upColor: up, downColor: down, borderVisible: false, wickUpColor: up, wickDownColor: down,
      color: chartTheme.line, lineColor: chartTheme.line, topColor: chartTheme.areaTop, bottomColor: chartTheme.areaBottom,
      priceLineStyle: LineStyle.Dotted,
    })
    const volume = chart.addSeries(HistogramSeries, {
      priceScaleId: 'volume', priceFormat: { type: 'volume' }, priceLineVisible: false, lastValueVisible: false,
    })
    volume.priceScale().applyOptions({ scaleMargins: { top: .86, bottom: .015 } })
    handle.current = { chart, price, volume, markers: createSeriesMarkers(price, []) }
    setViewReady(true)
    fit.current = true
    applied.current = []
    const unsubscribe = link.register(s.id, (time, range) => {
      suppress.current = true
      if (range && current.current.syncTime && !current.current.replay) {
        const data = values.current
        const from = Math.max(Number(range.from), data[0]?.time ?? Infinity)
        const to = Math.min(Number(range.to), data.at(-1)?.time ?? -Infinity)
        if (from < to) chart.timeScale().setVisibleRange({ from: utc(from), to: utc(to) })
      }
      if (current.current.sync && !range) {
        const item = findBar(values.current, time)
        if (item) chart.setCrosshairPosition(item.close, utc(item.time), price)
        else chart.clearCrosshairPosition()
      }
      suppress.current = false
    })
    function pointer(event: MouseEventParams<Time>) {
      const time = typeof event.time === 'number' ? event.time : null
      setHoverTime(time)
      if (current.current.sync && !suppress.current) link.send(s.id, time)
    }
    function draw(event: MouseEventParams<Time>) {
      const kind = drawMode.current
      if (!kind || !event.point || typeof event.time !== 'number' || (event.paneIndex ?? 0) !== 0) return
      const priceValue = price.coordinateToPrice(event.point.y)
      if (priceValue === null) return
      const point = { time: event.time, value: priceValue }
      if (kind === 'trend' && !firstPoint.current) {
        firstPoint.current = point
        setDrawing('Select the end of the trendline')
        return
      }
      if (kind === 'trend' && firstPoint.current?.time === point.time) return
      const { settings, change: update } = current.current
      const replacement = { id: editId.current ?? crypto.randomUUID(), kind,
        a: firstPoint.current ?? point, b: kind === 'trend' ? point : undefined }
      update({ drawings: editId.current ? settings.drawings.map(d => d.id === editId.current ? replacement : d)
        : [...settings.drawings, replacement] })
      editId.current = null
      drawMode.current = null
      firstPoint.current = null
      setDrawing(null)
    }
    async function rangeChanged(range: LogicalRange | null) {
      if (!range || suppress.current || current.current.replay) return
      if (current.current.syncTime && current.current.active) {
        const visible = chart.timeScale().getVisibleRange()
        if (visible) link.send(s.id, null, visible)
      }
      const { live: market, key } = state.current
      const cursor = market.data?.next_cursor
      if (range.from > 18 || request.current || cursor == null || cursor === seenCursor.current) return
      request.current = true
      seenCursor.current = cursor
      try {
        const { symbol, timeframe } = current.current.settings
        const page = await getBars(symbol, timeframe, 600, cursor)
        if (key !== state.current.key) return
        query.setQueryData<BarPage>(barsKey(symbol, timeframe), previous => {
          if (!previous || previous.connection_key !== page.connection_key) return previous
          return { ...previous, bars: mergeBars(previous.bars, page.bars), next_cursor: page.next_cursor, coverage: page.coverage }
        })
        setLoadError('')
      } catch (error) {
        seenCursor.current = null
        setLoadError(message(error))
      } finally {
        request.current = false
      }
    }
    chart.subscribeCrosshairMove(pointer)
    chart.subscribeClick(draw)
    chart.timeScale().subscribeVisibleLogicalRangeChange(rangeChanged)
    return () => {
      unsubscribe()
      chart.remove()
      handle.current = null
    }
  }, [s.id, s.type, link, query])
  useEffect(() => {
    const h = handle.current
    if (!h) return
    const changed = previousInstrument.current !== symbolFrame
    if (changed) {
      previousInstrument.current = symbolFrame
      applied.current = []
      seenCursor.current = null
      setHoverTime(null)
      setLoadError('')
      fit.current = true
    }
    const base = 10 ** digits
    h.price.applyOptions({ priceFormat: import.meta.env.MODE === 'mobile'
      ? { type: 'custom', base, minMove: 1 / base, formatter: (price: number) => price.toFixed(digits) }
      : { type: 'price', precision: digits, minMove: 10 ** -digits } })
    const list = bars ?? []
    const old = applied.current
    if (!changed && old === list) return
    const canUpdate = old.length > 0 && list.length >= old.length && list.length <= old.length + 1 &&
      list[old.length - 1]?.time === old.at(-1)?.time && s.type !== 'Heikin-Ashi' &&
      old.every((bar, index) => index === old.length - 1 || bar === list[index])
    suppress.current = true
    if (canUpdate) {
      const delta = list.slice(old.length - 1)
      for (const [index, point] of candles(delta, s.type).entries()) {
        h.price.update(point)
        h.volume.update(volumePoint(delta[index]))
      }
    } else {
      const range = h.chart.timeScale().getVisibleLogicalRange()
      const prepend = !changed && old[0] ? list.findIndex(item => item.time === old[0].time) : 0
      if (s.type === 'Baseline' && list[0] && (changed || fit.current)) h.price.applyOptions({ baseValue: { type: 'price', price: list[0].close } })
      h.price.setData(candles(list, s.type))
      h.volume.setData(list.map(volumePoint))
      if (range && prepend > 0) h.chart.timeScale().setVisibleLogicalRange({ from: range.from + prepend, to: range.to + prepend })
    }
    if (list.length && (fit.current || replay)) {
      fitRecentBars(h.chart, list)
      fit.current = false
    }
    suppress.current = false
    applied.current = list
  }, [bars, digits, s.type, symbolFrame, viewReady, Boolean(replay)])

  const replaying = replay !== undefined
  const cutoff = replay?.at(-1)?.time
  const tradeLevels = useMemo(() => {
    if (replaying) return []
    const levels: Array<{ key: string; title: string; price: number; color: string; lineStyle: LineStyle }> = []
    const add = (key: string, title: string, price: number | null | undefined, color: string, lineStyle: LineStyle) => {
      if (price != null && Number.isFinite(price) && price !== 0) levels.push({ key, title, price, color, lineStyle })
    }
    for (const position of props.positions ?? []) {
      if (position.symbol !== s.symbol) continue
      add(position.ticket + ':entry', (position.side === 'buy' ? 'Buy ' : 'Sell ') + position.lots,
        position.entry_price, position.side === 'buy' ? up : down, LineStyle.Dashed)
      add(position.ticket + ':sl', 'SL', position.sl, down, LineStyle.Dotted)
      add(position.ticket + ':tp', 'TP', position.tp, up, LineStyle.Dotted)
    }
    for (const order of props.chartOrders?.pending ?? []) {
      if (order.symbol !== s.symbol) continue
      const color = order.side === 'buy' ? up : down
      add(order.ticket + ':order', order.label + ' ' + order.lots, order.price, color, LineStyle.Dashed)
      add(order.ticket + ':limit', order.label + ' price', order.stop_limit, color, LineStyle.Dotted)
      add(order.ticket + ':order-sl', 'SL', order.sl, down, LineStyle.Dotted)
      add(order.ticket + ':order-tp', 'TP', order.tp, up, LineStyle.Dotted)
    }
    return levels
  }, [props.positions, props.chartOrders?.pending, s.symbol, replaying])

  useEffect(() => {
    const h = handle.current
    if (!h || !viewReady) return
    const lines = tradeLevels.map(({ key, ...level }) => h.price.createPriceLine({ ...level,
      lineWidth: 1, axisLabelVisible: true, lineVisible: true }))
    return () => { if (handle.current === h) lines.forEach(line => h.price.removePriceLine(line)) }
  }, [tradeLevels, viewReady, s.type])

  const firstTradeBar = bars?.[0]?.time
  const lastTradeBar = bars?.at(-1)?.time
  useEffect(() => {
    const h = handle.current
    if (!h || !viewReady || replaying || !props.chartOrders?.fills.length) return
    const markers: SeriesMarker<Time>[] = []
    for (const fill of props.chartOrders.fills) {
      if (fill.symbol !== s.symbol) continue
      const bar = orderBar(values.current, fill.time, intervalSeconds[s.timeframe])
      if (!bar || !Number.isFinite(fill.price)) continue
      const buy = fill.side === 'buy'
      markers.push({ time: utc(bar.time), position: 'atPriceMiddle', price: fill.price,
        color: buy ? up : down, shape: buy ? 'arrowUp' : 'arrowDown',
        text: (fill.closing ? 'Close' : buy ? 'Buy' : 'Sell') + ' ' + fill.lots })
    }
    const trades = createSeriesMarkers(h.price, markers.sort((a, b) => Number(a.time) - Number(b.time)), { autoScale: false })
    return () => { if (handle.current === h) trades.detach() }
  }, [props.chartOrders?.fills, replaying, firstTradeBar, lastTradeBar, s.symbol, s.timeframe, s.type, viewReady])
  const attached = s.attachments.some(item => 'revision_id' in item) ? layer.data : undefined
  const rawOverlay = useMemo(() => {
    if (liveDraft) return layer.data ?? props.overlay
    if (!props.overlay || !replaying || !attached) return props.overlay ?? attached
    return {
      plots: [...attached.plots, ...props.overlay.plots], visuals: [...attached.visuals, ...props.overlay.visuals ?? []],
      signals: [...attached.signals, ...props.overlay.signals], markers: [...attached.markers, ...props.overlay.markers ?? []],
    }
  }, [props.overlay, replaying, attached, liveDraft, layer.data])
  const closedBar = bars?.findLast(bar => bar.is_closed)
  const lastClosedTime = closedBar?.time
  const overlay = useMemo(() => {
    if (!rawOverlay) return
    const visuals = visibleSignalShapes(rawOverlay, cutoff ?? Infinity)
    const outcomes: NonNullable<Overlay['markers']> = []
    const signals = rawOverlay.signals.filter(signal => {
      if (cutoff !== undefined && signal.time > cutoff) return false
      const exit = signalExit(signal, values.current)
      if (!exit) return true
      outcomes.push({ time: exit.time, value: exit.price, text: `${signal.side.toUpperCase()} ${exit.label}`,
        color: exit.label === 'TP' ? up : down, atPrice: true })
      return false
    })
    if (visuals === rawOverlay.visuals && signals.length === rawOverlay.signals.length) return rawOverlay
    return { ...rawOverlay, visuals, signals, markers: [...rawOverlay.markers ?? [], ...outcomes] }
  }, [rawOverlay, cutoff, firstTradeBar, closedBar])
  const scoredZones = useMemo(() => currentScoredZones(overlay?.visuals, lastClosedTime), [overlay?.visuals, lastClosedTime])
  const hasScoredZones = scoredZones.length > 0 || (lastClosedTime !== undefined &&
    overlay?.visuals?.some(item => item.kind === 'zone' && item.stats && item.time <= lastClosedTime))
  const frame = useMemo(() => mirrorCode ? mirrorFrame(s.symbol, s.timeframe, overlay, s.drawings, bars ?? []) : '',
    [mirrorCode, s.symbol, s.timeframe, overlay, s.drawings, bars])
  const mirror = useMt5Mirror(mirrorCode, frame)
  useEffect(() => {
    const h = handle.current
    if (!h) return
    h.chart.priceScale('right').applyOptions({ mode: s.logarithmic ? PriceScaleMode.Logarithmic : PriceScaleMode.Normal })
    const priceLines: IPriceLine[] = []
    const lines: ISeriesApi<'Line'>[] = []
    for (const d of s.drawings) {
      if (d.kind === 'horizontal' && (!replaying || d.a.time <= (cutoff ?? 0))) priceLines.push(h.price.createPriceLine({ price: d.a.value, color: '#9a630c',
        lineStyle: LineStyle.Dashed, lineWidth: 1, axisLabelVisible: true, title: 'Level' }))
      if (d.kind === 'trend' && d.b && (!replaying || Math.max(d.a.time, d.b.time) <= (cutoff ?? 0))) {
        const line = h.chart.addSeries(LineSeries, { color: '#9a630c', lineWidth: 2, lastValueVisible: false,
          priceLineVisible: false, autoscaleInfoProvider: () => null })
        line.setData([d.a, d.b].sort((a, b) => a.time - b.time).map(point => ({ ...point, time: utc(point.time) })))
        lines.push(line)
      }
    }
    return () => {
      if (handle.current !== h) return
      priceLines.forEach(line => h.price.removePriceLine(line))
      lines.forEach(line => h.chart.removeSeries(line))
    }
  }, [s.logarithmic, s.drawings, s.type, viewReady, replaying, cutoff])

  const plotLayout = JSON.stringify((overlay?.plots ?? []).map(({ points: _points, ...plot }) => plot))
  useEffect(() => {
    const h = handle.current
    if (!h) return
    const definitions = JSON.parse(plotLayout) as Array<Omit<Plot, 'points'>>
    const created: Array<ISeriesApi<'Line'> | ISeriesApi<'Histogram'>> = []
    const panes = new Map<string, number>()
    for (const [index, plot] of definitions.entries()) {
      if (plot.visible === false) continue
      const isPane = plot.target !== 'overlay' && plot.target !== 'price'
      const paneName = plot.target + '/' + (plot.id.includes(':') ? plot.id.split(':')[0] : '')
      if (isPane && !panes.has(paneName)) panes.set(paneName, panes.size + 1)
      const paneIndex = isPane ? panes.get(paneName) : 0
      const options = { color: plot.color || colors[index % colors.length], priceLineVisible: false, lastValueVisible: plot.price_labels ?? true,
        title: plot.title || plot.id.split(':').at(-1), autoscaleInfoProvider: isPane ? undefined : () => null }
      const series = plot.kind === 'histogram' ? h.chart.addSeries(HistogramSeries, options, paneIndex)
        : h.chart.addSeries(LineSeries, { ...options, lineWidth: plot.width ?? 2, lineVisible: !plot.line_breaks,
          crosshairMarkerVisible: !plot.line_breaks }, paneIndex)
      created.push(series)
    }
    const chartPanes = h.chart.panes()
    const mainPane = chartPanes[0]
    for (const [name, index] of panes) {
      const ratio = paneSizes.current.get(name) ?? Math.min(.3, .8 / panes.size)
      chartPanes[index].setStretchFactor(mainPane.getStretchFactor() * ratio)
    }
    plotSeries.current = created
    return () => {
      plotSeries.current = []
      if (handle.current !== h) return
      for (const [name, index] of panes) {
        paneSizes.current.set(name, chartPanes[index].getStretchFactor() / mainPane.getStretchFactor())
      }
      created.forEach(series => h.chart.removeSeries(series))
    }
  }, [plotLayout, s.type, viewReady])

  useEffect(() => {
    const h = handle.current
    if (!h || !overlay) return
    const allowed = (time: number) => !replaying || time <= (cutoff ?? 0)
    const activeSeries = plotSeries.current
    const detach: Array<() => void> = []
    let visibleIndex = 0
    for (const [index, plot] of overlay.plots.entries()) {
      if (plot.visible === false) continue
      const series = activeSeries[visibleIndex++]
      if (!series) break
      const points = plot.points.filter(p => allowed(p.time))
      series.setData(points.map(p =>
        p.value === null ? { time: utc(p.time) } : { time: utc(p.time), value: p.value }))
      if (plot.line_breaks && plot.kind !== 'histogram') {
        const primitive = lineWithGaps(h.chart, series, points, plot.color || colors[index % colors.length], plot.width ?? 2)
        series.attachPrimitive(primitive)
        detach.push(() => series.detachPrimitive(primitive))
      }
    }
    const markers: SeriesMarker<Time>[] = overlay.signals.filter(item => allowed(item.time)).map(signal => {
      const buying = signal.side?.toLowerCase() === 'buy'
      return { time: utc(signal.time), position: buying ? 'belowBar' : 'aboveBar', color: buying ? up : down,
        shape: buying ? 'arrowUp' : 'arrowDown', text: signal.side?.toUpperCase() || 'SIGNAL' }
    })
    for (const marker of overlay.markers ?? []) if (allowed(marker.time)) markers.push(marker.atPrice ? {
      time: utc(marker.time), position: 'atPriceMiddle', price: marker.value, shape: 'circle', color: marker.color, text: marker.text,
    } : { time: utc(marker.time), position: 'inBar', shape: 'circle', color: marker.color, text: marker.text })
    h.markers.setMarkers(markers.sort((a, b) => Number(a.time) - Number(b.time)))
    const geometry = overlay.visuals?.length
      ? indicatorGeometry(h.chart, h.price, overlay.visuals.filter(item => allowed(item.time)), () => values.current, scoredZones)
      : undefined
    if (geometry) h.price.attachPrimitive(geometry)
    return () => {
      if (handle.current !== h) return
      // The layout cleanup can already have removed the series.
      if (plotSeries.current === activeSeries) detach.forEach(remove => remove())
      if (geometry) h.price.detachPrimitive(geometry)
      h.markers.setMarkers([])
    }
  }, [overlay, plotLayout, cutoff, replaying, s.type, viewReady, scoredZones])

  useEffect(() => {
    const h = handle.current
    const scenes = pine.data?.scenes
    if (!h || !viewReady || !scenes?.length) return
    const geometry = pineGeometry(h.chart, h.price, scenes)
    h.price.attachPrimitive(geometry)
    return () => { if (handle.current === h) h.price.detachPrimitive(geometry) }
  }, [pine.data, s.type, viewReady])

  useEffect(() => {
    const h = handle.current
    const base = live.data?.bars
    const other = comparison.data?.bars
    if (!h || !base?.length || !other?.length || !s.compare || replaying) return
    const common = Math.max(base[0].time, other[0].time)
    h.chart.priceScale('left').applyOptions({ visible: true })
    const series = [base, other].map((history, index) => {
      const visible = history.filter(bar => bar.time >= common)
      const start = visible[0]?.close
      const line = h.chart.addSeries(LineSeries, { priceScaleId: 'left', color: colors[index + 1], lineWidth: 2,
        title: index ? s.compare : s.symbol, priceLineVisible: false,
        priceFormat: { type: 'custom', formatter: (x: number) => x.toFixed(2) + '%' } })
      if (start) line.setData(visible.map(bar => ({ time: utc(bar.time), value: (bar.close / start - 1) * 100 })))
      return line
    })
    return () => {
      if (handle.current !== h) return
      series.forEach(line => h.chart.removeSeries(line))
      h.chart.priceScale('left').applyOptions({ visible: false })
    }
  }, [replaying, comparison.data, live.data?.bars, s.compare, s.symbol, s.type, viewReady])

  useEffect(() => {
    const time = props.focusTime
    if (time === undefined || !handle.current) return
    const index = values.current.findIndex(bar => bar.time >= time)
    if (index >= 0) handle.current.chart.timeScale().setVisibleLogicalRange({ from: index - 35, to: index + 25 })
  }, [props.focusTime, symbolFrame])

  function mode(kind: 'horizontal' | 'trend', id?: string) {
    const next = drawMode.current === kind && !id ? null : kind
    drawMode.current = next
    editId.current = id ?? null
    firstPoint.current = null
    setDrawing(next === 'horizontal' ? 'Select a price level on the chart' : next ? 'Select the start of the trendline' : null)
  }

  const hover = bars && findBar(bars, hoverTime)
  const last = hover ?? bars?.at(-1)
  const previous = bars && (hover ? bars[bars.indexOf(hover) - 1] : bars.at(-2))
  const delta = last && previous ? last.close - previous.close : 0
  const percent = previous?.close ? delta / previous.close * 100 : undefined
  const display = (n?: number) => n?.toFixed(digits) ?? '—'
  const oldest = bars?.[0]?.time
  const latest = bars?.at(-1)?.time
  const failure = live.error ?? layer.error ?? comparison.error
  const indicatorError = layer.data?.diagnostics.find(item => item.severity === 'error')?.message ?? pine.data?.errors[0]
  const quickIntervals = props.compact ? ['M5', 'H1', 'D1'] : ['M1', 'M5', 'M15', 'H1', 'H4', 'D1']
  const quickSelected = quickIntervals.includes(s.timeframe)

  function resetView() {
    const chart = handle.current?.chart
    if (!chart) return
    props.resetChartHeight?.()
    chart.priceScale('right', 0).setAutoScale(true)
    fitRecentBars(chart, values.current)
    chart.clearCrosshairPosition()
    setHoverTime(null)
  }

  return <section className={'price-card ' + (active ? 'selected' : '')} hidden={props.hidden}
    onPointerDown={props.select} onWheel={props.select} onFocus={props.select} aria-label={s.symbol + ' chart'}
    onKeyDown={event => {
      if (event.key !== 'Escape' || !tool) return
      event.preventDefault()
      setTool(false)
      toolsButton.current?.focus()
    }}>
    <div className="chart-toolbar">
      <div className="chart-market-controls">
        <label className="select-button symbol-button">
          <ChartNoAxesCombined size={15} aria-hidden="true"/><select aria-label="Chart symbol" value={s.symbol} disabled={replaying}
            onChange={event => change({ symbol: event.target.value, drawings: [] })}>
            {!instruments.some(item => item.symbol === s.symbol) && <option>{s.symbol}</option>}
            {instruments.map(item => <option key={item.symbol}>{item.symbol}</option>)}
          </select><ChevronDown size={12} aria-hidden="true"/>
        </label>
        <div className="toolbar-divider"/>
        <div className="interval-group" role="group" aria-label="Quick intervals">
          {quickIntervals.map(frame =>
            <button key={frame} disabled={replaying} aria-pressed={frame === s.timeframe} className={frame === s.timeframe ? 'selected-control' : ''}
              onClick={() => change({ timeframe: frame })}>{frame}</button>)}
        </div>
        <label className={'select-button timeframe-select' + (quickSelected ? ' quick-selected' : '')} title="All timeframes">
          <select value={s.timeframe} aria-label="Timeframe" disabled={replaying} onChange={event => change({ timeframe: event.target.value })}>
            {intervals.map(frame => <option key={frame}>{frame}</option>)}
          </select><ChevronDown size={12} aria-hidden="true"/>
        </label>
        <div className="toolbar-divider"/>
        <label className="select-button chart-type"><CandlestickChart size={16} aria-hidden="true"/>
          <select aria-label="Chart type" value={s.type} onChange={event => change({ type: event.target.value as ChartSettings['type'] })}>
            {chartTypes.map(type => <option key={type}>{type}</option>)}
          </select><ChevronDown size={12} aria-hidden="true"/>
        </label>
      </div>
      <div className="chart-tool-controls">
        <div className="chart-action-group" role="group" aria-label="Drawing tools">
          <button className="icon-button" aria-label="Draw horizontal line" title="Horizontal line"
            aria-pressed={!!drawing && drawMode.current === 'horizontal'} onClick={() => mode('horizontal')}><Minus size={17}/></button>
          <button className="icon-button" aria-label="Draw trendline" title="Trendline"
            aria-pressed={!!drawing && drawMode.current === 'trend'} onClick={() => mode('trend')}><MoveRight size={17}/></button>
          <button ref={toolsButton} className={'icon-button ' + (tool ? 'selected-control' : '')} aria-label="Chart settings and drawings"
            title="Chart settings and drawings" aria-expanded={tool} onClick={() => setTool(!tool)}><SlidersHorizontal size={15}/></button>
        </div>
        <div className="chart-action-group" role="group" aria-label="Chart view">
          {import.meta.env.MODE !== 'mobile' && !replaying && !props.hidden && <MarketBrief symbol={s.symbol} timeframe={s.timeframe}
            connectionKey={live.data?.connection_key} closedBar={closedBar} attachments={liveDraft ? [] : s.attachments}/>}
          {props.toggleMirror && <button className="icon-button" title="Mirror to MT5" aria-label="Mirror to MT5"
            aria-pressed={!!mirrorCode} onClick={props.toggleMirror}>
            <Monitor size={15}/></button>}
          <button className="icon-button" title="Return to latest" aria-label="Return to latest" onClick={() => handle.current?.chart.timeScale().scrollToRealTime()}><Crosshair size={15}/></button>
          {props.toggleMaximize && <button className="icon-button" title={props.maximized ? 'Restore layout' : 'Maximize chart'} aria-label={props.maximized ? 'Restore layout' : 'Maximize chart'}
            onClick={props.toggleMaximize}>{props.maximized ? <Minimize size={15}/> : <Maximize size={15}/>}</button>}
        </div>
      </div>
    </div>
    {mirrorCode && <div className="chart-mirror">
      <span role="status">{mirror?.error ?? (mirror?.connected ? 'MT5 connected' : 'Waiting for MT5')}
        {overlay?.provisional && ' · Forming candle'}</span>
      <label>Pairing code <input key={mirrorCode} className="mono" aria-label="MT5 pairing code" defaultValue={mirrorCode}
        title="To reconnect an attached MT5 advisor, paste its pairing code and press Enter."
        onFocus={event => event.target.select()} onKeyDown={event => {
          if (event.key === 'Enter') event.currentTarget.blur()
        }} onBlur={event => {
          const code = event.currentTarget.value.trim().toLowerCase()
          event.currentTarget.value = mirrorCode
          if (/^[0-9a-f]{32}$/.test(code) && code !== mirrorCode) props.changeMirrorCode?.(code)
        }}/></label>
      {mirror?.port ? <span>{import.meta.env.MODE === 'mobile' ? 'Windows terminal server' : 'Server'} <code>http://127.0.0.1:{mirror.port}</code></span> : null}
    </div>}
    <div className="chart-info">
      <div className="quote-title">
        <strong>{s.symbol}</strong><span className="quote-frame">{s.timeframe}</span>
        {instrument?.description && <span className="quote-description" title={instrument.description}>{instrument.description}</span>}
        {s.type === 'Heikin-Ashi' && <span>Raw OHLC</span>}
        {replaying && <span>Replay</span>}
        {props.tradingMode !== 'Research' && <span>{props.tradingMode}</span>}
      </div>
      <div className="quote-readout">
        <dl className="ohlc" aria-label="Candle prices">
          {(['open', 'high', 'low', 'close'] as const).map(key => <div key={key}>
            <dt title={key}><span className="ohlc-label">{key}</span><span aria-hidden="true">{key[0].toUpperCase()}</span></dt>
            <dd>{display(last?.[key])}</dd>
          </div>)}
        </dl>
        {last && previous && <span className={'quote-change ' + (delta < 0 ? 'quote-down' : 'quote-up')}
          title="Change from previous close">{signed(delta, digits)}{percent !== undefined && ' (' + signed(percent) + '%)'}</span>}
      </div>
      {last && <div className="chart-subline"><span>Tick vol <b>{last.tick_volume.toLocaleString()}</b></span>
        <span><time dateTime={new Date(last.time * 1000).toISOString()}>{stamp(last.time)}</time>
          {' · '}{last.is_closed ? 'Closed bar' : 'Open bar'}</span></div>}
    </div>
    {(s.attachments.length > 0 || props.clearPreview) && <div className="chart-indicators" role="group" aria-label="Chart indicators">
      {s.attachments.map((item, index) => {
        const title = item.title || 'Indicator ' + (index + 1)
        return <div className="chart-indicator" key={item.id ?? ('revision_id' in item ? item.revision_id : title) + ':' + index}>
          <span title={title}>{title}</span>
          {'pine_id' in item && <button className="icon-button" title={title + ' settings'}
            aria-label={title + ' settings'} onClick={() => setPineSettingsId(item.id)}><SlidersHorizontal size={14}/></button>}
          <button className="icon-button" title={'Remove ' + title} aria-label={'Remove ' + title}
            onClick={() => change({ attachments: s.attachments.filter((_, i) => i !== index) })}><X size={14}/></button>
        </div>
      })}
      {props.clearPreview && <div className="chart-indicator">
        <span>Indicator preview</span>
        <button className="icon-button" title="Clear indicator preview" aria-label="Clear indicator preview"
          onClick={props.clearPreview}><X size={14}/></button>
      </div>}
    </div>}
    <div className="plot-wrap">
      {tool && <div className="chart-tools-popover">
        <label><input type="checkbox" checked={s.logarithmic} onChange={event => change({ logarithmic: event.target.checked })}/> Logarithmic scale</label>
        {!replaying && <label>Compare returns <select value={s.compare ?? ''} onChange={event => change({ compare: event.target.value || undefined })}>
          <option value="">Off</option>{instruments.filter(item => item.symbol !== s.symbol).map(item => <option key={item.symbol}>{item.symbol}</option>)}
        </select></label>}
        {tradeLevels.map(level => <div className="drawing-row" key={level.key}>
          <span>{level.title}</span><span className="mono">{display(level.price)}</span>
        </div>)}
        {s.drawings.map((d, index) => <div key={d.id} className="drawing-row"><button className="drawing-edit" title="Redraw" disabled={d.locked} onClick={() => mode(d.kind, d.id)}>{d.kind === 'trend' ? 'Trendline' : 'Level'} {index + 1}</button>
          <button aria-label={d.locked ? 'Unlock drawing' : 'Lock drawing'} className="icon-button" onClick={() => change({ drawings: s.drawings.map(item => item.id === d.id ? { ...item, locked: !item.locked } : item) })}>{d.locked ? <Lock size={13}/> : <Unlock size={13}/>}</button>
          <button aria-label="Delete drawing" className="icon-button" disabled={d.locked} onClick={() => change({ drawings: s.drawings.filter(item => item.id !== d.id) })}><Trash2 size={13}/></button>
        </div>)}
      </div>}
      <div className={'chart-canvas ' + (drawing ? 'drawing' : '')} ref={host}/>
      {hasScoredZones && <ZoneProbabilities zones={scoredZones} timeframe={s.timeframe} digits={digits}/>}
      {drawing && <div className="chart-float">{drawing} <button onClick={() => mode(drawMode.current!)}>Cancel</button></div>}
      {(!bars?.length && !replay) && <div className="chart-empty">{failure ? message(failure) : live.isPending ? 'Loading market history…' : 'No bars in this interval'}</div>}
      {(loadError || indicatorError || (failure && bars?.length)) &&
        <div className="chart-float error-note">{loadError || indicatorError || message(failure)}</div>}
    </div>
    <div className="chart-footer">
      <div className="chart-ranges" role="group" aria-label="Chart date range">
        {chartRanges.map(({ label, days }) => {
          const from = latest === undefined ? undefined : latest - days * 86400
          const range = latest !== undefined && from !== undefined && oldest !== undefined && from >= oldest
            ? { from: utc(from), to: utc(latest) } : undefined
          return <button key={label} disabled={!range}
            title={range ? `Show the latest ${days} ${days === 1 ? 'day' : 'days'}` : 'Range exceeds loaded history'}
            onClick={() => {
              const scale = handle.current?.chart.timeScale()
              if (!scale || !range) return
              const start = scale.timeToIndex(range.from, true)
              const end = scale.timeToIndex(range.to)
              if (start !== null && end !== null) {
                scale.setVisibleLogicalRange({ from: start, to: end + (end - start + 1) * .06 })
              }
            }}>{label}</button>
        })}
        <button disabled={!bars?.length} title="Fit all loaded bars" aria-label="All loaded · Fit chart"
          onClick={() => handle.current?.chart.timeScale().fitContent()}>All loaded</button>
      </div>
      <div className="chart-footer-status">
        <button className="chart-reset-view" disabled={!bars?.length} onClick={resetView}>Reset view</button>
        <span title={live.data?.next_cursor != null && !replaying ? 'Scroll left to load earlier bars' : undefined}>
          {bars?.length.toLocaleString() ?? '0'} bars loaded
        </span>
        <span title="Time axis uses UTC">UTC</span>
        <a href="https://www.tradingview.com/" target="_blank" rel="noreferrer">TradingView</a>
      </div>
    </div>
    {pineSettings && <PineSettings attachment={pineSettings} close={() => setPineSettingsId(undefined)} save={attachment => {
      change({ attachments: s.attachments.map(item => item.id === attachment.id ? attachment : item) })
      setPineSettingsId(undefined)
    }}/>}
  </section>
}
