import { useEffect, useRef, useState } from 'react'
import { useQueryClient } from '@tanstack/react-query'
import { CandlestickSeries, ColorType, LineStyle, createChart, createSeriesMarkers, type Time, type UTCTimestamp } from 'lightweight-charts'
import { Camera, ChartNoAxesCombined } from 'lucide-react'
import { api, ApiError, message } from '../api'
import { intervals, stamp, type Bar, type ChartSettings, type Instrument } from '../types'
import { BriefModels, briefModelKey } from './BriefModels'
import { BriefSections, briefAttachments, utcTime, type ChartBriefReport, type ReportLanguage } from './brief-display'
import { useBars } from './market'
import './analysis.css'

type Annotation = { id: 'close' | 'upper' | 'lower'; price: number; time: number | null; label: string; note: string }
type AnalysisReport = ChartBriefReport & {
  chart: { bars: Array<Pick<Bar, 'time' | 'open' | 'high' | 'low' | 'close'>>; annotations: Annotation[] }
  model_error?: string
  requested_model?: string | null
}

const annotationColors = { close: '#73ddda', upper: '#e8b45d', lower: '#c7a6ff' }

function SnapshotChart({ report, digits }: { report: AnalysisReport; digits: number }) {
  const host = useRef<HTMLDivElement>(null)
  const [selected, setSelected] = useState<Annotation['id']>('close')
  const { bars, annotations } = report.chart
  const note = annotations.find(item => item.id === selected) ?? annotations[0]
  const persian = report.report_language === 'Persian'

  useEffect(() => {
    if (!host.current) return
    const chart = createChart(host.current, {
      autoSize: true,
      layout: { background: { type: ColorType.Solid, color: '#121b23' }, textColor: '#a3b2bf', attributionLogo: true },
      grid: { vertLines: { color: '#23313b' }, horzLines: { color: '#23313b' } },
      rightPriceScale: { borderColor: '#2d3b46' },
      timeScale: { rightOffset: 4, borderColor: '#2d3b46', timeVisible: report.timeframe !== 'D1', secondsVisible: false },
      localization: { timeFormatter: (time: Time) => typeof time === 'number' ? stamp(time) : String(time) },
    })
    const base = 10 ** digits
    const series = chart.addSeries(CandlestickSeries, {
      upColor: '#48c9a9', downColor: '#f17889', borderVisible: false,
      wickUpColor: '#48c9a9', wickDownColor: '#f17889', priceLineVisible: false, lastValueVisible: false,
      priceFormat: import.meta.env.MODE === 'mobile'
        ? { type: 'custom', base, minMove: 1 / base, formatter: (price: number) => price.toFixed(digits) }
        : { type: 'price', precision: digits, minMove: 10 ** -digits },
    })
    series.setData(bars.map(bar => ({ ...bar, time: bar.time as UTCTimestamp })))
    annotations.forEach(item => series.createPriceLine({
      price: item.price, color: annotationColors[item.id], title: item.label,
      lineWidth: 1, lineStyle: item.id === 'close' ? LineStyle.Solid : LineStyle.Dashed, axisLabelVisible: true,
    }))
    const close = annotations.find(item => item.time !== null)
    if (close) createSeriesMarkers(series, [{
      time: close.time as UTCTimestamp, position: 'aboveBar', color: annotationColors.close,
      shape: 'circle', text: close.label,
    }])
    chart.timeScale().fitContent()
    return () => chart.remove()
  }, [annotations, bars, digits, report.timeframe])

  return <figure className="panel analysis-chart" aria-label={`${report.instrument} ${report.timeframe} annotated chart`}>
    <figcaption>
      <div><strong>{report.instrument}</strong> <span className="quote-frame">{report.timeframe}</span></div>
      <span>Frozen at {utcTime(report.as_of_utc)} · {report.source === 'fixture' ? 'Synthetic feed' : 'MT5'}</span>
    </figcaption>
    <div className="analysis-chart-scene">
      <div ref={host} className="analysis-chart-canvas"/>
      {note && <div className="analysis-chart-note" lang={persian ? 'fa' : 'en'} dir={persian ? 'rtl' : 'ltr'} aria-live="polite">
        <strong>{note.label}</strong><p>{note.note}</p>
      </div>}
    </div>
    <div className="analysis-annotation-controls" role="group" aria-label="Chart annotations">
      {annotations.map(item => <button key={item.id} type="button" aria-pressed={note?.id === item.id}
        onClick={() => setSelected(item.id)}>
        <i style={{ color: annotationColors[item.id] }} aria-hidden="true"/>
        {item.label} <span className="mono">{item.price.toFixed(digits)}</span>
      </button>)}
    </div>
  </figure>
}

export default function Analysis({ initial, instruments }: { initial: ChartSettings; instruments: Instrument[] }) {
  const [symbol, setSymbol] = useState(initial.symbol)
  const [timeframe, setTimeframe] = useState(initial.timeframe)
  const [language, setLanguage] = useState<ReportLanguage>('English')
  const [model, setModel] = useState('')
  const [report, setReport] = useState<AnalysisReport>()
  const [failure, setFailure] = useState<{ text: string; id?: string }>()
  const [running, setRunning] = useState(false)
  const request = useRef<AbortController | null>(null)
  const queries = useQueryClient()
  const feed = useBars(symbol, timeframe)
  const closed = feed.data?.bars.findLast(bar => bar.is_closed)

  useEffect(() => () => request.current?.abort(), [])

  async function capture() {
    const connection = feed.data?.connection_key
    if (!closed || !connection || request.current) return
    const controller = new AbortController()
    request.current = controller
    setFailure(undefined)
    setRunning(true)
    try {
      const attachments = symbol === initial.symbol && timeframe === initial.timeframe ? briefAttachments(initial.attachments) : []
      const next = await api<AnalysisReport>(import.meta.env.MODE === 'mobile' ? '/chart-analysis' : '/market-brief', 'POST', {
        symbol, timeframe, connection_key: connection, bar_time: closed.time, bar_revision: closed.revision,
        report_language: language,
        ...(import.meta.env.MODE === 'mobile' ? {} : { include_chart: true, ...(model ? { model } : {}) }),
        ...(attachments.length ? { attachments } : {}),
      }, undefined, { signal: controller.signal })
      if (!controller.signal.aborted) setReport(next)
    } catch (reason) {
      if (!controller.signal.aborted) setFailure({ text: message(reason), id: reason instanceof ApiError ? reason.requestId : undefined })
    } finally {
      request.current = null
      if (!controller.signal.aborted) {
        if (import.meta.env.MODE !== 'mobile') void queries.invalidateQueries({ queryKey: briefModelKey })
        setRunning(false)
      }
    }
  }

  const digits = Math.max(0, Math.min(12, instruments.find(item => item.symbol === report?.instrument)?.digits ?? 5))
  return <div className="analysis-page">
    <form className="panel analysis-controls" onSubmit={event => { event.preventDefault(); void capture() }}>
      <div className="analysis-market-options">
        <label>Instrument<select value={symbol} disabled={running} onChange={event => setSymbol(event.target.value)}>
          {!instruments.some(item => item.symbol === symbol) && <option>{symbol}</option>}
          {instruments.map(item => <option key={item.symbol}>{item.symbol}</option>)}
        </select></label>
        <label>Timeframe<select value={timeframe} disabled={running} onChange={event => setTimeframe(event.target.value)}>
          {intervals.map(frame => <option key={frame}>{frame}</option>)}
        </select></label>
        <label>Report language<select value={language} disabled={running} onChange={event => setLanguage(event.target.value as ReportLanguage)}>
          <option value="English">English</option><option value="Persian" lang="fa">فارسی</option>
        </select></label>
      </div>
      {import.meta.env.MODE !== 'mobile' && <BriefModels model={model} change={setModel} locked={running} expanded/>}
      <div className="analysis-capture">
        <p className="muted">{import.meta.env.MODE === 'mobile' ? 'Freeze completed candles to review the price range and market evidence.' :
          'Captures completed candles and sends a compact summary through the gateway.'}</p>
        <button className="button primary" disabled={!closed || !feed.data?.connection_key}
          aria-disabled={running || undefined} type="submit">
          <Camera size={16} aria-hidden="true"/>{running ? 'Capturing…' : report ? 'Capture new snapshot' : 'Capture analysis'}
        </button>
      </div>
    </form>
    {running && <p role="status" className="analysis-status muted">Preparing the frozen chart and written brief…</p>}
    {!running && (failure || feed.isError) && <div role="alert" className="panel analysis-status">
      {failure?.text ?? message(feed.error)} {failure?.id && <small>Request ID <code>{failure.id}</code></small>}
    </div>}
    {report ? <div className="analysis-result" aria-busy={running}>
      <SnapshotChart key={`${report.instrument}:${report.timeframe}:${report.as_of_utc}:${report.latest_closed_bar_revision}`}
        report={report} digits={digits}/>
      <article className="panel analysis-report" aria-label="Written analysis">
        <h2>Written analysis</h2>
        {import.meta.env.MODE !== 'mobile' && report.model_error && <p className="analysis-model-error" role="status">Chart-derived brief · {report.model_error}</p>}
        {import.meta.env.MODE !== 'mobile' && report.requested_model && <p className="muted analysis-model-name">{report.requested_model}</p>}
        <BriefSections report={report}/>
      </article>
    </div> : !running && <div className="panel analysis-empty">
      <ChartNoAxesCombined size={23} aria-hidden="true"/>
      <p>{closed ? 'Capture analysis to see an annotated chart and written brief.' : 'Waiting for a completed candle.'}</p>
    </div>}
  </div>
}
