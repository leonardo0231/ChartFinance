import { useEffect, useMemo, useRef, useState, type FormEvent } from 'react'
import { useQuery, useQueryClient } from '@tanstack/react-query'
import { ColorType, LineSeries, createChart, type UTCTimestamp } from 'lightweight-charts'
import { ChevronLeft, ChevronRight, Download, FlaskConical, Play, Square } from 'lucide-react'
import { api, message } from '../api'
import { downloadMobile, hasMobileBridge } from '../mobile'
import { stamp, type Bar, type ChartSettings, type Overlay, type Point, type Revision,
  type Run, type Script, type Snapshot } from '../types'
import './backtests.css'

type Param = { type: string; default: string | number | boolean; choices?: string[]; min?: number; max?: number }
type Model = 'ohlc' | 'tick'
type Costs = {
  initial_cash: number | null; volume: number | null; commission: number | null; slippage_points: number | null;
  swap_per_lot_per_day: number | null; spread_points: number | null; currency_conversion: number | null;
  sl: number | null; tp: number | null;
}
type Sample = 'full' | 'in_sample' | 'out_of_sample'
type Settings = Partial<Costs> & {
  model: Model; sample: Sample; from: number; to: number; split?: number;
  strict?: boolean; parameters?: Record<string, unknown>
}
type Trade = {
  id: number; side: string; volume: number; entry_time: number; exit_time: number;
  entry_price: number; exit_price: number; pnl: number; exit_reason: string
}
type Marker = { time: number; side: string; kind: 'entry' | 'exit'; reason?: string }
type Dataset = Snapshot & { model?: Model; warmup_count?: number; account_currency?: string }
type Finished = {
  metrics: Record<string, number | string | boolean | null>
  equity: Array<Point & { drawdown_pct: number }>
  trades: Trade[]; markers: Marker[]
  metadata: { snapshot: Dataset; fill_model: string; settings: Settings & { warnings?: string[] } }
}
type Job = Omit<Run, 'result'> & {
  result?: Finished | null; settings: Settings; duration_ms?: number
}
type Axis = { name: string; values: number[] }
type AxisInput = { name: string; min: string; max: string; steps: number }
type SweepCell = {
  x: number; y: number; run_id: string; status: string; return_pct: number | null; error?: { message: string }
}
type Sweep = {
  id: string; snapshot_id: string; status: string; axes: [Axis, Axis]; created_at: string;
  error?: string; cells?: SweepCell[]
}
type Props = {
  chart: ChartSettings
  onTrade: (snapshot: Snapshot, time: number, markers: Overlay) => void
}

const baseCosts: Costs = {
  initial_cash: 10_000, volume: 0.1, commission: 0, slippage_points: 0,
  swap_per_lot_per_day: 0, spread_points: null, currency_conversion: 1,
  sl: null, tp: null,
}
const costFields: readonly [key: keyof Costs, label: string, min: number | undefined, step: string][] = [
  ['initial_cash', 'Starting equity', 1, '0.01'],
  ['volume', 'Volume (lots)', 0.000001, 'any'],
  ['spread_points', 'Spread override (points)', 0, 'any'],
  ['slippage_points', 'Slippage (points)', 0, 'any'],
  ['commission', 'Commission / lot / side', 0, '0.01'],
  ['swap_per_lot_per_day', 'Swap / lot / UTC day', undefined, '0.01'],
  ['currency_conversion', 'Profit-to-account rate', 0.000000001, 'any'],
  ['sl', 'Stop price', 0.000000000001, 'any'],
  ['tp', 'Target price', 0.000000000001, 'any'],
]
const nullableCosts = new Set<keyof Costs>(['spread_points', 'sl', 'tp'])
const frameMinutes: Record<string, number> = { M1: 1, M5: 5, M15: 15, M30: 30, H1: 60, H4: 240, D1: 1440 }
const colors = ['#8da7ff', '#e9b975']
const pageSize = 15
const amount = (value: unknown, places = 2) => typeof value === 'number'
  ? value.toLocaleString('en-US', { maximumFractionDigits: places, minimumFractionDigits: places }) : '—'
const utcDate = (value: string) => value ? new Date(value + 'T00:00:00Z').getTime() / 1000 : undefined
const inProgress = (status: string) => status === 'queued' || status === 'running'

function defaultAxis(name: string, schema: Record<string, Param>): AxisInput {
  const param = schema[name]
  const center = Number(param.default)
  const isInteger = param.type === 'integer'
  const radius = isInteger ? 1 : Math.max(0.01, Math.abs(center) / 5)
  const min = Math.max(param.min ?? -Infinity, center - radius)
  const max = Math.min(param.max ?? Infinity, center + radius)
  return { name, min: String(min), max: String(max), steps: isInteger && max - min < 2 ? 2 : 3 }
}

function Heatmap({ sweep, activeId, onResult }: { sweep: Sweep; activeId: string; onResult: (id: string) => void }) {
  const [horizontal, vertical] = sweep.axes
  const cells = sweep.cells ?? []
  const byIndex = new Map(cells.map(cell => [cell.x + ':' + cell.y, cell]))
  const edge = cells.reduce((max, cell) => Math.max(max, Math.abs(cell.return_pct ?? 0)), 0) || 1
  return <div className="table-scroll sweep-grid">
    <table>
      <caption>Parameter heatmap · net return (%)</caption>
      <thead><tr>
        <th scope="col"><span>{vertical.name} ↓</span><span>{horizontal.name} →</span></th>
        {horizontal.values.map(value => <th scope="col" key={value}>{String(value)}</th>)}
      </tr></thead>
      <tbody>{vertical.values.map((yValue, y) => <tr key={yValue}>
        <th scope="row">{String(yValue)}</th>
        {horizontal.values.map((xValue, x) => {
          const cell = byIndex.get(x + ':' + y)
          const label = horizontal.name + ' ' + xValue + ', ' + vertical.name + ' ' + yValue
          const value = cell?.return_pct
          const complete = cell?.status === 'completed' && typeof value === 'number'
          if (!complete) return <td key={xValue}><span className="sweep-pending"
            aria-label={label + ': ' + (cell?.error?.message || cell?.status || 'queued')}
            title={cell?.error?.message}>{cell?.status ?? 'queued'}</span></td>
          const tone = value < 0 ? '340 58%' : '163 49%'
          const lightness = 16 + Math.round(Math.abs(value) / edge * 14)
          const percent = (value > 0 ? '+' : '') + amount(value)
          return <td key={xValue}>
            <button type="button" className={cell.run_id === activeId ? 'selected' : ''}
              style={{ backgroundColor: value === 0 ? '#253244' : 'hsl(' + tone + ' ' + lightness + '%)' }}
              aria-label={'Open ' + label + ': return ' + percent + '%'}
              aria-pressed={cell.run_id === activeId} onClick={() => onResult(cell.run_id)}>{percent}%</button>
          </td>
        })}
      </tr>)}</tbody>
    </table>
  </div>
}

function EquityChart({ results }: { results: Finished[] }) {
  const host = useRef<HTMLDivElement>(null)
  useEffect(() => {
    if (!host.current || !results.length) return
    const chart = createChart(host.current, {
      autoSize: true,
      layout: {
        attributionLogo: false, background: { type: ColorType.Solid, color: '#101824' },
        textColor: '#98a8bc', fontSize: 11,
        panes: { separatorColor: '#202b3a', separatorHoverColor: '#364a65', enableResize: true },
      },
      grid: { vertLines: { color: '#1b2635' }, horzLines: { color: '#1b2635' } },
      rightPriceScale: { borderColor: '#202b3a', minimumWidth: 65 },
      timeScale: { borderColor: '#202b3a', timeVisible: true, secondsVisible: false },
    })
    results.forEach((result, index) => {
      const equity = chart.addSeries(LineSeries, {
        color: colors[index], lineWidth: 2, priceLineVisible: false, lastValueVisible: false,
      })
      equity.setData(result.equity.map(point => ({ time: point.time as UTCTimestamp, value: point.value })))
      const drawdown = chart.addSeries(LineSeries, {
        color: colors[index], lineWidth: 1, priceLineVisible: false, lastValueVisible: false,
        priceFormat: { type: 'percent', precision: 2, minMove: 0.01 },
      }, 1)
      drawdown.setData(result.equity.map(point => ({
        time: point.time as UTCTimestamp, value: -point.drawdown_pct,
      })))
    })
    chart.panes()[0]?.setStretchFactor(2)
    chart.timeScale().fitContent()
    return () => chart.remove()
  }, [results])
  return <div className="research-geometry" aria-label="Equity and drawdown over time">
    <div className="research-chart" ref={host}/>
    <div className="research-axis research-axis-equity">Equity</div>
    <div className="research-axis research-axis-drawdown">Drawdown</div>
  </div>
}

function ReturnDistribution({ trades }: { trades: Trade[] }) {
  const { buckets, edge, tallest } = useMemo(() => {
    const length = 12
    const largest = trades.reduce((value, trade) => Math.max(value, Math.abs(trade.pnl)), 0)
    const edge = Math.max(0.01, largest)
    const buckets = Array<number>(length).fill(0)
    for (const trade of trades) {
      const index = Math.min(length - 1, Math.floor((trade.pnl + edge) / (edge * 2) * length))
      buckets[index]++
    }
    return { buckets, edge, tallest: Math.max(1, ...buckets) }
  }, [trades])
  return <details className="research-options">
    <summary>Trade return distribution</summary>
    <div className="research-distribution" aria-label="Net profit and loss by trade">
      <div className="research-buckets" role="list">
        {buckets.map((count, index) => {
          const low = amount(edge * (index / 6 - 1))
          const high = amount(edge * ((index + 1) / 6 - 1))
          const text = count + ' trades, ' + low + ' to ' + high
          return <div role="listitem" key={index} aria-label={text} title={text} className={index < 6 ? 'loss' : 'gain'}>
            <span style={{ height: (count / tallest * 100) + '%' }}/>
          </div>
        })}
      </div>
      <div className="research-distribution-axis muted">
        <span>{amount(-edge)}</span><span>0</span><span>{amount(edge)}</span>
      </div>
    </div>
  </details>
}

function alignedTime(bars: Bar[], time: number) {
  let low = 0, high = bars.length - 1
  while (low <= high) {
    const mid = (low + high) >>> 1
    if (bars[mid].time <= time) low = mid + 1
    else high = mid - 1
  }
  return bars[Math.max(0, high)]?.time ?? time
}

function similar(a: Job, b: Job, compareModel: boolean) {
  const assumptions = Object.keys(baseCosts) as (keyof Costs)[]
  if (a.id === b.id || a.snapshot_id !== b.snapshot_id || b.status !== 'completed' ||
      a.settings.from !== b.settings.from || a.settings.to !== b.settings.to ||
      !assumptions.every(key => a.settings[key] === b.settings[key])) return false
  if (!compareModel) return a.settings.model === b.settings.model
  return a.settings.model !== b.settings.model && a.revision_id === b.revision_id &&
    JSON.stringify(a.settings.parameters) === JSON.stringify(b.settings.parameters)
}

function variantLabel(combined: boolean) {
  return combined ? 'Combined · XAUUSD M15 Confluence' : 'Price Action Signals alone'
}

function jobLabel(job: Job, scripts?: Script[]) {
  const script = scripts?.find(item => item.latest_revision === job.revision_id)
  const parameters = job.settings.parameters ?? {}
  if (script?.id === 'xauusd-m15-strategy' && typeof parameters.combined === 'boolean') {
    const version = parameters.combined && parameters.entry_version ? ' ' + parameters.entry_version : ''
    return variantLabel(parameters.combined) + version + ' / ' + job.id.slice(0, 6)
  }
  const params = Object.entries(parameters).map(([name, value]) => name + ' ' + String(value))
  return [script?.title || ('Revision ' + job.revision_id.slice(0, 7)),
    params.join(' · ') || undefined, job.id.slice(0, 6)].filter(Boolean).join(' / ')
}

export default function BacktestsPanel({ chart, onTrade }: Props) {
  const client = useQueryClient()
  const scripts = useQuery({
    queryKey: ['scripts'], queryFn: () => api<Script[]>('/scripts'),
    select: items => items.filter(item => item.kind === 'strategy'),
  })
  const snapshots = useQuery({ queryKey: ['snapshots'], queryFn: () => api<Dataset[]>('/snapshots') })
  const jobs = useQuery({
    queryKey: ['backtests'], queryFn: () => api<Job[]>('/backtests'),
    refetchInterval: query => query.state.data?.some(item => inProgress(item.status)) ? 800 : false,
  })
  const sweeps = useQuery({
    queryKey: ['sweeps'], queryFn: () => api<Sweep[]>('/sweeps'),
    refetchInterval: query => query.state.data?.some(item => inProgress(item.status)) ? 900 : false,
  })
  const [scriptChoice, setScriptChoice] = useState('')
  const scriptId = scriptChoice || scripts.data?.[0]?.id || ''
  const versions = useQuery({
    queryKey: ['script', scriptId], queryFn: () => api<Script>('/scripts/' + scriptId), enabled: !!scriptId,
  })
  const [revisionChoice, setRevisionChoice] = useState('')
  const revision = versions.data?.revisions?.find(item => item.id === revisionChoice)
    ?? versions.data?.revisions?.[0]
  const schema = (revision?.manifest.parameters ?? {}) as Record<string, Param>
  const scope = revision?.manifest.deployment
  const symbol = scope?.symbol ?? chart.symbol
  const timeframe = scope?.timeframe ?? chart.timeframe
  const tickOnly = revision?.manifest.tick_only === true
  const [parameters, setParameters] = useState<Record<string, string | number | boolean>>({})
  const numericParams = Object.entries(schema).filter(([, param]) => ['number', 'integer'].includes(param.type))
  const [axisInputs, setAxisInputs] = useState<Partial<Record<number, AxisInput>>>({})
  const axisChoices = [0, 1].map(index => axisInputs[index] ??
    (numericParams[index] ? defaultAxis(numericParams[index][0], schema) : null))
  const [datasetId, setDatasetId] = useState('')
  const datasets = snapshots.data?.filter(item =>
    (!scope || (item.symbol === symbol && item.timeframe === timeframe)) && (!tickOnly || item.tick_count > 0))
  const dataset = datasets?.find(item => item.id === datasetId)
  const [modelChoice, setModel] = useState<Model>('ohlc')
  const model = tickOnly ? 'tick' : modelChoice
  const [barCountChoice, setBarCount] = useState<number>()
  const barCount = barCountChoice ?? (tickOnly && scriptId === 'xauusd-m15-strategy' ? 16 : 500)
  const [fromDate, setFromDate] = useState('')
  const [toDate, setToDate] = useState('')
  const [strict, setStrict] = useState(true)
  const [sample, setSample] = useState<Sample>('full')
  const [split, setSplit] = useState('')
  const [costs, setCosts] = useState(baseCosts)
  const [conversionEdited, setConversionEdited] = useState(false)
  const [selectedId, setSelectedId] = useState('')
  const [compareId, setCompareId] = useState('')
  const [compareModel, setCompareModel] = useState(false)
  const [page, setPage] = useState(0)
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')
  const [exporting, setExporting] = useState<'csv' | 'json'>()
  const [exportError, setExportError] = useState('')
  const [sweepChoice, setSweepChoice] = useState('')
  const sweepId = sweepChoice || sweeps.data?.[0]?.id || ''
  const sweep = useQuery({
    queryKey: ['sweep', sweepId], queryFn: () => api<Sweep>('/sweeps/' + sweepId), enabled: !!sweepId,
    refetchInterval: query => query.state.data && inProgress(query.state.data.status) ? 550 : false,
  })
  const activeId = selectedId || jobs.data?.[0]?.id || ''

  async function shareExport(format: 'csv' | 'json') {
    if (exporting) return
    setExporting(format)
    setExportError('')
    try {
      const url = `/api/v1/backtests/${encodeURIComponent(activeId)}/export?format=${format}`
      await downloadMobile(url, `chartfinance-backtest.${format}`, format === 'csv' ? 'text/csv' : 'application/json')
    } catch (reason) { setExportError(message(reason)) }
    finally { setExporting(undefined) }
  }
  const active = useQuery({
    queryKey: ['backtest', activeId],
    queryFn: () => api<Job>('/backtests/' + activeId), enabled: !!activeId,
    refetchInterval: query => query.state.data && inProgress(query.state.data.status) ? 450 : false,
  })
  const run = active.data
  const alternatives = jobs.data?.filter(job => run && similar(run, job, compareModel)) ?? []
  const hasModelRun = jobs.data?.some(job => run && similar(run, job, true))
  const alternativeId = alternatives.find(job => job.id === compareId)?.id
  const comparison = useQuery({
    queryKey: ['backtest', alternativeId],
    queryFn: () => api<Job>('/backtests/' + alternativeId), enabled: !!alternativeId, staleTime: Infinity,
  })
  const result = run?.result
  const other = alternativeId ? comparison.data?.result : null
  const results = useMemo(() => result ? other ? [result, other] : [result] : [], [result, other])
  const maxPage = Math.max(0, Math.ceil((result?.trades.length ?? 0) / pageSize) - 1)
  const tradePage = Math.min(page, maxPage)
  const warmup = Math.max(120, Number(revision?.manifest.warmup_bars ?? 0))

  function resetRevision(next?: Revision) {
    setRevisionChoice(next?.id ?? '')
    setParameters({})
    setAxisInputs({})
  }

  function changeModel(next: Model) {
    setModel(next)
    if (next === 'tick' && !dataset) {
      const target = Math.max(1, Math.floor(90_000 / (5 * (frameMinutes[timeframe] ?? 60))))
      setBarCount(Math.min(barCount, target))
    }
  }

  function reuseSnapshot(job: Job) {
    setDatasetId(job.snapshot_id)
    setModel(job.settings.model)
    setStrict(job.settings.strict ?? true)
    setCosts({ ...baseCosts, ...Object.fromEntries(
      Object.keys(baseCosts).map(key => [key, job.settings[key as keyof Costs] ?? baseCosts[key as keyof Costs]]),
    ) })
    setConversionEdited(job.settings.currency_conversion !== 1)
    setSample(job.settings.sample ?? 'full')
    setSplit(job.settings.split ? new Date(job.settings.split * 1000).toISOString().slice(0, 10) : '')
    setError('')
  }

  async function launch(isSweep = false) {
    if (!revision || busy) return
    setError('')
    setBusy(true)
    try {
      const axes = isSweep ? axisChoices.map(axis => {
        if (!axis?.min.trim() || !axis.max.trim()) throw new Error('Enter a minimum and maximum for both axes.')
        return { ...axis, min: Number(axis.min), max: Number(axis.max) }
      }) : undefined
      const input = dataset || await api<Dataset>('/snapshots', 'POST', {
        symbol, timeframe, model, limit: barCount,
        start: utcDate(fromDate), end: utcDate(toDate), warmup,
      })
      setDatasetId(input.id)
      client.setQueryData<Dataset[]>(['snapshots'], data =>
        [input, ...(data ?? []).filter(item => item.id !== input.id)])
      const settings = {
        ...costs, currency_conversion: conversionEdited ? costs.currency_conversion : undefined,
        snapshot_id: input.id, revision_id: revision.id, parameters, strict, model, sample, split: utcDate(split),
      }
      if (isSweep) {
        const next = await api<Sweep>('/sweeps', 'POST', { ...settings, axes })
        setSweepChoice(next.id)
        client.setQueryData(['sweep', next.id], next)
        client.setQueryData<Sweep[]>(['sweeps'], data => [next, ...(data ?? [])])
        await client.invalidateQueries({ queryKey: ['backtests'] })
        return
      }
      const newJob = await api<Job>('/backtests', 'POST', settings)
      client.setQueryData(['backtest', newJob.id], newJob)
      client.setQueryData<Job[]>(['backtests'], data => [newJob, ...(data ?? [])])
      setSelectedId(newJob.id)
      setCompareId('')
      setCompareModel(false)
      setPage(0)
    } catch (e) { setError(message(e)) }
    finally { setBusy(false) }
  }

  function startBacktest(event: FormEvent) {
    event.preventDefault()
    void launch()
  }

  async function cancelSweep() {
    try {
      const stopped = await api<Sweep>('/sweeps/' + sweepId + '/cancel', 'POST')
      client.setQueryData(['sweep', stopped.id], stopped)
      await Promise.all([
        client.invalidateQueries({ queryKey: ['sweeps'] }),
        client.invalidateQueries({ queryKey: ['backtests'] }),
        client.invalidateQueries({ queryKey: ['backtest', activeId] }),
      ])
    } catch (e) { setError(message(e)) }
  }

  async function cancelJob() {
    if (!run) return
    try {
      const stopped = await api<Job>('/backtests/' + run.id + '/cancel', 'POST')
      client.setQueryData(['backtest', stopped.id], stopped)
      await client.invalidateQueries({ queryKey: ['backtests'] })
    } catch (e) { setError(message(e)) }
  }

  async function openTrade(time: number) {
    if (!run || !result) return
    setError('')
    try {
      const snapshot = await api<Snapshot>('/snapshots/' + run.snapshot_id + '?data=true')
      const bars = snapshot.bars ?? []
      onTrade(snapshot, alignedTime(bars, time), {
        plots: [],
        signals: result.markers.map(marker => ({
          time: alignedTime(bars, marker.time),
          side: marker.kind === 'exit' ? 'close' : marker.side,
          reason: marker.kind === 'entry' ? 'Strategy entry' : (marker.reason ?? 'Strategy exit'),
        })),
      })
    } catch (e) { setError(message(e)) }
  }

  const runFailure = run?.error && typeof run.error === 'object' && 'message' in run.error
    ? String(run.error.message) : 'The calculation did not finish.'
  const queryError = scripts.error ?? versions.error ?? snapshots.error ?? jobs.error ?? active.error ??
    comparison.error ?? sweeps.error ?? sweep.error
  const sweepActive = sweeps.data?.some(item => inProgress(item.status))
  const cellTotal = sweep.data?.cells?.length ?? 0
  const cellsDone = sweep.data?.cells?.filter(cell => !inProgress(cell.status)).length ?? 0
  return <section className="research-panel" aria-label="Backtest workspace">
    <form className="research-controls" onSubmit={startBacktest}>
      <div className="form-grid research-form">
        <label>Strategy
          <select value={scriptId} onChange={event => { setScriptChoice(event.target.value); resetRevision() }}>
            {!scriptId && <option value="">Choose a strategy</option>}
            {scripts.data?.map(script => <option value={script.id} key={script.id}>{script.title}</option>)}
          </select>
        </label>
        <label>Revision
          <select value={revision?.id ?? ''} onChange={event =>
            resetRevision(versions.data?.revisions?.find(item => item.id === event.target.value))}>
            {!revision && <option value="">No saved revision</option>}
            {versions.data?.revisions?.map(item => <option value={item.id} key={item.id}>Revision {item.number} · {item.sha256.slice(0, 8)}</option>)}
          </select>
        </label>
        <label>Dataset
          <select value={dataset?.id ?? ''} onChange={event => {
            const selection = datasets?.find(item => item.id === event.target.value)
            setDatasetId(event.target.value)
            setModel(selection?.model ?? 'ohlc')
          }}>
            <option value="">New snapshot · {symbol} {timeframe}</option>
            {datasets?.map(item => <option value={item.id} key={item.id}>
              {item.symbol} {item.timeframe} · {item.bar_count} bars · {item.sha256.slice(0, 6)}
            </option>)}
          </select>
        </label>
        <label>Fill model
          <select value={model} disabled={tickOnly} onChange={event => changeModel(event.target.value as Model)}>
            {!tickOnly && <option value="ohlc">OHLC · next bar</option>}
            <option value="tick" disabled={!!dataset && !dataset.tick_count}>Ticks · {tickOnly ? 'ordered' : 'next'} Bid/Ask</option>
          </select>
        </label>
        <button type="submit" className="button primary research-run" disabled={!revision || busy}>
          <Play size={15}/> {busy ? 'Preparing…' : 'Run backtest'}
        </button>
      </div>
      {dataset && <div className="research-range muted">
        <span>{dataset.bar_count.toLocaleString()} closed bars</span>
        {!!dataset.tick_count && <span>{dataset.tick_count.toLocaleString()} saved ticks</span>}
        <span>{stamp(dataset.from)} → {stamp(dataset.to)}</span>
        {!!dataset.warmup_count && <span>{dataset.warmup_count} warmup bars</span>}
      </div>}
      {Object.keys(schema).length > 0 && <div className="form-grid research-parameters">
        {Object.entries(schema).map(([key, param]) => {
          const variant = key === 'combined' && scope?.parameters.combined === true
          const entryVersion = key === 'entry_version' && scriptId === 'xauusd-m15-strategy'
          if (entryVersion && parameters.combined === false) return null
          return <label key={key}>{variant ? 'Strategy variant' : entryVersion ? 'Combined entry version' : key.replaceAll('_', ' ')}
            {param.type === 'boolean' || param.type === 'choice'
              ? <select value={String(parameters[key] ?? param.default)} onChange={event =>
                setParameters({ ...parameters, [key]: param.type === 'boolean' ? event.target.value === 'true' : event.target.value })}>
                {(param.type === 'boolean' ? ['true', 'false'] : param.choices ?? []).map(value =>
                  <option value={value} key={value}>{variant ? variantLabel(value === 'true') : value}</option>)}
              </select>
              : <input type="number" required min={param.min ?? undefined} max={param.max ?? undefined}
                  step={param.type === 'integer' ? 1 : 'any'} value={String(parameters[key] ?? param.default)}
                  onChange={event => setParameters({ ...parameters, [key]: event.target.value === '' ? '' : Number(event.target.value) })}/>}
          </label>
        })}
      </div>}
      <details className="research-options">
        <summary>History range and execution costs</summary>
        <div className="form-grid research-extra">
          {!dataset && <>
            <label>Maximum closed bars<input required type="number" min="1" max={20_000 - warmup}
              value={barCount || ''} onChange={event => setBarCount(Number(event.target.value))}/></label>
            <label>From date (UTC)<input type="date" value={fromDate} onChange={event => setFromDate(event.target.value)}/></label>
            <label>End date, exclusive (UTC)<input type="date" value={toDate} onChange={event => setToDate(event.target.value)}/></label>
          </>}
          {costFields.map(([key, label, min, step]) => <label key={key}>{label}
            <input type="number" min={min} step={step} required={!nullableCosts.has(key)}
              placeholder={key === 'spread_points' ? 'Recorded spread' : undefined} value={costs[key] ?? ''}
              onChange={event => {
                if (key === 'currency_conversion') setConversionEdited(event.target.value !== '')
                setCosts(current => ({ ...current, [key]: event.target.value === '' ? null : Number(event.target.value) }))
              }}/>
          </label>)}
          {model === 'tick' && <label className="research-check"><input type="checkbox" checked={strict}
            onChange={event => setStrict(event.target.checked)}/> Require complete tick coverage</label>}
          <label>Evaluation window
            <select value={sample} onChange={event => setSample(event.target.value as Sample)}>
              <option value="full">Full snapshot</option>
              <option value="in_sample">In-sample</option>
              <option value="out_of_sample">Out-of-sample</option>
            </select>
          </label>
          {sample !== 'full' && <label>Split date (UTC)
            <input type="date" required value={split} onChange={event => setSplit(event.target.value)}/>
          </label>}
        </div>
      </details>
      {revision && numericParams.length >= 2 && <details className="research-options">
        <summary>Parameter sweep</summary>
        <div className="sweep-inputs">
          {axisChoices.map((axis, index) => {
            if (!axis) return null
            const title = index === 0 ? 'X' : 'Y'
            const setAxis = (changes: Partial<AxisInput>) =>
              setAxisInputs(previous => ({ ...previous, [index]: { ...axis, ...changes } }))
            return <fieldset key={index}>
              <legend>{title} axis</legend>
              <label>Parameter
                <select aria-label={title + ' axis parameter'} value={axis.name}
                  onChange={event => setAxis(defaultAxis(event.target.value, schema))}>
                  {numericParams.map(([name]) => <option key={name} value={name}>{name}</option>)}
                </select>
              </label>
              <label>Minimum<input type="number" step="any" aria-label={title + ' axis minimum'} value={axis.min}
                onChange={event => setAxis({ min: event.target.value })}/></label>
              <label>Maximum<input type="number" step="any" aria-label={title + ' axis maximum'} value={axis.max}
                onChange={event => setAxis({ max: event.target.value })}/></label>
              <label>Values<select aria-label={title + ' axis values'} value={axis.steps}
                onChange={event => setAxis({ steps: Number(event.target.value) })}>
                {[2, 3, 4, 5].map(count => <option key={count}>{count}</option>)}
              </select></label>
            </fieldset>
          })}
          <div className="sweep-launch">
            <button type="button" className="button" disabled={busy || sweepActive ||
              axisChoices[0]?.name === axisChoices[1]?.name}
              onClick={event => { if (event.currentTarget.form?.reportValidity()) void launch(true) }}>
              <Play size={14}/> Run sweep
            </button>
            <span className="muted">{(axisChoices[0]?.steps ?? 0) * (axisChoices[1]?.steps ?? 0)} combinations</span>
          </div>
        </div>
      </details>}
    </form>
    {(error || queryError) && <div role="alert" className="panel-notice negative">{error || message(queryError)}</div>}
    {!!sweepId && <section className="sweep-results" aria-label="Parameter sweep results">
      <div className="feature-toolbar sweep-toolbar">
        <label>Parameter sweeps
          <select value={sweepId} onChange={event => setSweepChoice(event.target.value)}>
            {sweeps.data?.map(item => <option key={item.id} value={item.id}>
              {item.axes.map(axis => axis.name).join(' × ')} · {item.id.slice(0, 6)} · {item.status}
            </option>)}
          </select>
        </label>
        {sweep.data && <span className="muted" role="status">{sweep.data.status} · {cellsDone}/{cellTotal} resolved</span>}
        {sweep.data && inProgress(sweep.data.status) && <button type="button" className="button" onClick={cancelSweep}>
          <Square size={13}/> Cancel sweep
        </button>}
      </div>
      {sweep.data?.error && <div className="panel-notice muted">{sweep.data.error}</div>}
      {sweep.data && <Heatmap sweep={sweep.data} activeId={activeId} onResult={id => {
        setSelectedId(id); setCompareId(''); setCompareModel(false); setPage(0)
        void client.invalidateQueries({ queryKey: ['backtests'] })
      }}/>}
    </section>}
    {!activeId ? <div className="research-empty muted"><FlaskConical size={21}/>
      <p>Run a saved strategy on a snapshot to see its fills and performance.</p></div> :
    <div className="research-output">
      <div className="feature-toolbar research-runbar">
        <label>Results
          <select value={activeId} onChange={event => {
            setSelectedId(event.target.value); setCompareId(''); setCompareModel(false); setPage(0)
          }}>
            {!jobs.data?.some(job => job.id === activeId) && <option value={activeId}>
              {run ? jobLabel(run, scripts.data) + ' · ' + run.status : 'Loading result'}
            </option>}
            {jobs.data?.map(job => <option value={job.id} key={job.id}>{jobLabel(job, scripts.data)} · {job.status}</option>)}
          </select>
        </label>
        {run?.status === 'completed' && <label>Compare with
          <select value={alternativeId ?? ''} onChange={event => setCompareId(event.target.value)}
            disabled={!alternatives.length}>
            <option value="">{alternatives.length ? 'Select a comparable run' : 'No matching runs'}</option>
            {alternatives.map(job => <option value={job.id} key={job.id}>{jobLabel(job, scripts.data)}</option>)}
          </select>
        </label>}
        {hasModelRun && <label className="research-check">
          <input type="checkbox" checked={compareModel} onChange={event => {
            setCompareModel(event.target.checked); setCompareId('')
          }}/> Compare fill models
        </label>}
        <div className="research-results-actions">
          {run && inProgress(run.status) && <button className="button" onClick={cancelJob}><Square size={13}/> Cancel</button>}
          {result && run && <>
            <button className="button" disabled={!datasets?.some(item => item.id === run.snapshot_id)}
              onClick={() => reuseSnapshot(run)}>Use this snapshot</button>
            {import.meta.env.MODE === 'mobile' && hasMobileBridge() ? (['csv', 'json'] as const).map(format =>
              <button key={format} type="button" className="button" disabled={!!exporting} onClick={() => void shareExport(format)}>
                {format === 'csv' && <Download size={14} aria-hidden="true"/>}
                {exporting === format ? 'Preparing…' : format.toUpperCase()}
              </button>
            ) : <>
              <a className="button" href={'/api/v1/backtests/' + activeId + '/export?format=csv'} download><Download size={14}/> CSV</a>
              <a className="button" href={'/api/v1/backtests/' + activeId + '/export?format=json'} download>JSON</a>
            </>}
          </>}
        </div>
      </div>
      {exportError && <div className="panel-notice negative" role="alert">{exportError}</div>}
      {!run && <div className="panel-notice muted" role="status">Loading backtest…</div>}
      {run && inProgress(run.status) && <div className="research-progress" role="status">
        <progress max={1} value={run.progress} aria-label="Backtest progress"/>
        <span>{run.status === 'queued' ? 'Queued' : 'Calculating ' + Math.round(run.progress * 100) + '%'}</span>
      </div>}
      {run?.status === 'failed' && <div className="panel-notice negative" role="alert">{runFailure}</div>}
      {run?.status === 'canceled' && <div className="panel-notice muted" role="status">Backtest canceled.</div>}
      {result && run && <>
        <div className="research-range muted">
          <span>{result.metadata.snapshot.symbol} {result.metadata.snapshot.timeframe} · {result.metadata.snapshot.account_currency ?? 'Account currency'}</span>
          <span>{result.metadata.fill_model}</span>
          {result.metadata.settings.sample === 'in_sample' && <span>In-sample · through {stamp(result.metadata.settings.to)}</span>}
          {result.metadata.settings.sample === 'out_of_sample' && <span>Out-of-sample · from {stamp(result.metadata.settings.from)}</span>}
          {typeof run.duration_ms === 'number' && <span>{run.duration_ms.toLocaleString()} ms</span>}
        </div>
        {result.metadata.settings.warnings?.map(warning => <div key={warning} className="panel-notice">{warning}</div>)}
        {Number(result.metrics.ambiguous_bars) > 0 && <div className="panel-notice muted">
          {String(result.metrics.ambiguous_bars)} OHLC bars reached both stop and target. The stop was filled first.
        </div>}
        <div className="research-metrics">
          {[
            ['Net return', 'return_pct'], ['Ending equity', 'ending_equity'], ['Max drawdown', 'max_drawdown_pct'],
            ['Closed trades', 'trade_count'], ['Win rate', 'win_rate'], ['Profit factor', 'profit_factor'], ['Fees + swap', 'costs'],
          ].map(([label, key]) => {
            const metric = (data: Finished) => {
              const value = data.metrics[key]
              if (value === null && key === 'profit_factor') return data.metrics.profit_factor_state === 'no_losses' ? 'No losses' : '—'
              return amount(value, key === 'trade_count' ? 0 : 2) +
                (typeof value === 'number' && ['return_pct', 'max_drawdown_pct', 'win_rate'].includes(key) ? '%' : '')
            }
            return <div key={key}>
              <span className="muted">{label}</span>
              <strong className={key === 'return_pct' ? Number(result.metrics[key]) < 0 ? 'negative' : 'positive' : ''}>{metric(result)}</strong>
              {other && <small>{metric(other)}</small>}
            </div>
          })}
        </div>
        {other && comparison.data && <div className="research-legend muted">
          {[run, comparison.data].map((job, index) => <span key={job.id}>
            <i style={{ backgroundColor: colors[index] }}/>{jobLabel(job, scripts.data)} · {job.settings.model === 'tick' ? 'Tick' : 'OHLC'}
          </span>)}
        </div>}
        <EquityChart results={results}/>
        {result.trades.length > 0 && <ReturnDistribution trades={result.trades}/>}
        <div className="research-trades">
          <div className="research-trades-header">
            <strong>Closed trades</strong><span className="muted">{result.trades.length.toLocaleString()} total</span>
          </div>
          {result.trades.length ? <>
            <div className="table-scroll"><table>
              <thead><tr><th>Side</th><th>Lots</th><th>Entry time</th><th>Entry price</th><th>Exit time</th>
                <th>Exit price</th><th>Net P&amp;L</th><th>Exit reason</th></tr></thead>
              <tbody>{result.trades.slice(tradePage * pageSize, (tradePage + 1) * pageSize).map(trade => <tr key={trade.id}>
                <td>{trade.side}</td><td>{amount(trade.volume, 2)}</td>
                <td><button type="button" onClick={() => openTrade(trade.entry_time)} aria-label={'Focus trade ' + trade.id + ' entry'}>{stamp(trade.entry_time)}</button></td>
                <td>{amount(trade.entry_price, 5)}</td>
                <td><button type="button" onClick={() => openTrade(trade.exit_time)} aria-label={'Focus trade ' + trade.id + ' exit'}>{stamp(trade.exit_time)}</button></td>
                <td>{amount(trade.exit_price, 5)}</td><td className={trade.pnl < 0 ? 'negative' : 'positive'}>{amount(trade.pnl)}</td>
                <td>{trade.exit_reason}</td>
              </tr>)}</tbody>
            </table></div>
            {maxPage > 0 && <div className="research-pages">
              <button className="button" type="button" disabled={tradePage === 0} aria-label="Previous page" onClick={() => setPage(tradePage - 1)}><ChevronLeft size={14}/></button>
              <span className="mono muted">{tradePage + 1} / {maxPage + 1}</span>
              <button className="button" type="button" disabled={tradePage === maxPage} aria-label="Next page" onClick={() => setPage(tradePage + 1)}><ChevronRight size={14}/></button>
            </div>}
          </> : <div className="panel-notice muted">This run has no closed trades.</div>}
        </div>
      </>}
    </div>}
  </section>
}
