import { lazy, Suspense, useEffect, useMemo, useRef, useState, type CSSProperties } from 'react'
import { useQuery } from '@tanstack/react-query'
import {
  Activity, ArrowDownUp, AudioWaveform, CandlestickChart, ChevronDown, CircleAlert, Code2,
  Check, Database, FlaskConical, Grid2X2, History, LayoutGrid, LoaderCircle, PanelRight, Pause, Play,
  Plus, RotateCcw, ScanLine, Shield, SkipForward, SlidersHorizontal, Square, X, Radio, FileChartColumn,
} from 'lucide-react'
import { api, message } from './api'
import { postMobile } from './mobile'
import { ChartResize, clampChartHeight } from './features/ChartResize'
import { PriceChart, chartLink } from './features/PriceChart'
import { Watchlist } from './features/Watchlist'
import { ExecutionModeDialog, Orders, Signals, TradeTicket, useExecutionMode, usePositions } from './features/Trading'
import { IndicatorPicker } from './features/IndicatorPicker'
import { useBars, useSymbols } from './features/market'
import { defaults, stamp, type Attachment, type Bar, type ChartOrders, type ChartSettings, type DraftPreview, type Overlay, type Snapshot, type Status, type Workspace } from './types'

const Editor = lazy(() => import('./features/Editor'))
const Backtests = lazy(() => import('./features/Backtests'))
const Analysis = lazy(() => import('./features/Analysis'))
const motion = () => window.matchMedia('(prefers-reduced-motion: reduce)').matches ? 'instant' as const : 'smooth' as const
const menu = [
  { page: 'market', label: 'Overview', icon: Activity }, { page: 'analysis', label: 'Analysis', icon: FileChartColumn },
  { page: 'editor', label: 'Editor', icon: Code2 },
  { page: 'backtests', label: 'Backtests', icon: FlaskConical }, { page: 'signals', label: 'Signals', icon: Radio },
  { page: 'orders', label: 'Orders', icon: ArrowDownUp },
] as const
type Page = typeof menu[number]['page'] | 'replay'
type Route = { page: Page; snapshot?: string; chart?: string; back?: 'backtests' }
type SavedWorkspace = { revision: number; document: Workspace | null }
type ReplayState = { settings: ChartSettings; snapshot: Snapshot; bars: Bar[]; first: number; head: number; layer?: Overlay }
const navGroups = [
  { label: 'Market', items: menu.slice(0, 2) },
  { label: 'Research', items: menu.slice(2, 4) },
  { label: 'Trading', items: menu.slice(4) },
]

function routeHref({ page, snapshot, chart, back }: Route) {
  const path = page === 'market' ? '/' : `/${page}`
  const search = new URLSearchParams()
  if (snapshot) search.set('snapshot', snapshot)
  if (chart) search.set('chart', chart)
  if (back) search.set('back', back)
  return search.size ? path + '?' + search : path
}

function readRoute(): Route {
  const search = new URLSearchParams(location.search)
  const page = location.pathname.replace(/^\/|\/$/g, '') || search.get('page')
  if (page === 'replay') return { page, snapshot: search.get('snapshot') ?? undefined,
    chart: search.get('chart') ?? undefined, back: search.get('back') === 'backtests' ? 'backtests' : undefined }
  return { page: menu.find(item => item.page === page)?.page ?? 'market' }
}

function replayState(snapshot: Snapshot, source: ChartSettings, layer?: Overlay): ReplayState {
  const bars = snapshot.bars ?? []
  const first = Math.max(0, bars.findIndex(bar => bar.time >= snapshot.from))
  const sameMarket = snapshot.symbol === source.symbol && snapshot.timeframe === source.timeframe
  return { snapshot, bars, first, head: layer ? bars.length - 1 : first, layer,
    settings: { ...source, symbol: snapshot.symbol, timeframe: snapshot.timeframe,
      drawings: sameMarket ? source.drawings : [], compare: undefined } }
}

type PlotPreview = { chart: string; symbol: string; timeframe: string; layer: Overlay; draft?: DraftPreview }

function Clock() {
  const [date, setDate] = useState(() => new Date())
  useEffect(() => {
    const timer = setInterval(() => setDate(new Date()), 1000)
    return () => clearInterval(timer)
  }, [])
  return <time className="utc-clock">{date.toISOString().slice(11, 19)} <span>UTC</span></time>
}

function Overview({ chart, status, layout }: { chart: ChartSettings; status?: Status; layout: number }) {
  const bars = useBars(chart.symbol, chart.timeframe).data
  const last = bars?.bars.at(-1)
  return <div className="overview-grid">
    <div className="overview-item"><span className="overview-icon teal"><AudioWaveform size={18}/></span>
      <div><span>Market source</span><strong>{status?.source === 'fixture' ? 'Offline fixture' : status?.connected ? 'MetaTrader 5' : 'Terminal disconnected'}</strong>
        <small>{status?.source === 'fixture' ? 'Simulated market history' : status?.account ?? 'Local terminal connection'}</small></div></div>
    <div className="overview-item"><span className="overview-icon blue"><Database size={17}/></span>
      <div><span>Loaded history</span><strong>{bars?.bars.length.toLocaleString() ?? '—'} <small>bars</small></strong>
        <small>{last ? 'Last bar · ' + stamp(last.time) : 'Waiting for history'}</small></div></div>
    <div className="overview-item"><span className="overview-icon violet"><LayoutGrid size={17}/></span>
      <div><span>Workspace layout</span><strong>{layout} {layout === 1 ? 'chart' : 'charts'}</strong>
        <small>{chart.symbol} · {chart.timeframe} active</small></div></div>
    <div className="overview-item"><span className="overview-icon amber"><Shield size={17}/></span>
      <div><span>Execution</span><strong>{status?.trading.mode ?? 'Checking status…'}</strong>
        {status && <small>{status.trading.demo_reconnecting ? 'Automation paused' : status.trading.armed ? 'Automation armed' : 'Automation disarmed'}</small>}</div></div>
  </div>
}

function StatusPanel({ status, close }: { status?: Status; close: () => void }) {
  const dialog = useRef<HTMLDialogElement>(null)
  useEffect(() => { dialog.current?.showModal() }, [])
  const fields = Object.entries(status ?? {}).filter(([key]) => key !== 'trading')
  return <dialog ref={dialog} aria-label="Service status" className="status-modal"
    onCancel={event => { event.preventDefault(); close() }} onClick={event => { if (event.target === event.currentTarget) close() }}>
      <div className="section-heading"><span><Activity size={17}/> Service status</span>
        <button className="icon-button" aria-label="Dismiss status" onClick={close}><X size={18}/></button></div>
      <dl>{fields.map(([key, value]) => <div key={key}><dt>{key.replaceAll('_', ' ')}</dt>
        <dd>{typeof value === 'object' && value !== null ? JSON.stringify(value) : String(value ?? '—')}</dd></div>)}</dl>
      {status?.trading.reason && <p className="panel-notice">{status.trading.reason}</p>}
  </dialog>
}

export function App() {
  const saved = useQuery({ queryKey: ['workspace'], queryFn: () => api<SavedWorkspace>('/workspace'), staleTime: Infinity })
  const status = useQuery({ queryKey: ['status'], queryFn: () => api<Status>('/status'), refetchInterval: 3500 })
  const instruments = useSymbols()
  const [workspace, setWorkspace] = useState(defaults)
  const hydrated = useRef(false)
  const [workspaceReady, setWorkspaceReady] = useState(false)
  const revision = useRef(0)
  const desired = useRef<Workspace>(defaults)
  const committed = useRef<Workspace>(defaults)
  const saving = useRef(false)
  const [saveState, setSaveState] = useState('Saved locally')
  const [active, setActive] = useState('1')
  const [maximized, setMaximized] = useState('')
  const [route, setRoute] = useState(readRoute)
  const page = route.page
  const [showIndicators, setShowIndicators] = useState(false)
  const [showReplayEditor, setShowReplayEditor] = useState(false)
  const navigation = useRef(0)
  const [editorOpened, setEditorOpened] = useState(false)
  const [showLayout, setShowLayout] = useState(false)
  const [showStatus, setShowStatus] = useState(false)
  const [showMode, setShowMode] = useState(false)
  const [showOrderTicket, setShowOrderTicket] = useState(false)
  const [orderSymbol, setOrderSymbol] = useState('')
  const execution = useExecutionMode()
  const [rail, setRail] = useState<'watch' | 'order'>('watch')
  const [hideRail, setHideRail] = useState(true)
  const [preview, setPreview] = useState<PlotPreview>()
  const [mirrorCodes, setMirrorCodes] = useState<Record<string, string>>({})
  const [replayPreview, setReplayPreview] = useState<{ snapshot: string; cutoff: number; layer: Overlay }>()
  const [sessionReplay, setReplay] = useState<ReplayState>()
  const replay = page === 'replay' && route.snapshot === sessionReplay?.snapshot.id ? sessionReplay : undefined
  const historical = useQuery({ queryKey: ['replay-snapshot', route.snapshot],
    queryFn: () => api<Snapshot>('/snapshots/' + encodeURIComponent(route.snapshot!) + '?data=true'),
    enabled: page === 'replay' && !!route.snapshot && !replay, staleTime: Infinity })
  const positions = usePositions(status.data?.trading, page === 'market')
  const chartOrders = useQuery({ queryKey: ['chart-orders', status.data?.trading.mode, status.data?.connection_key],
    queryFn: () => api<ChartOrders>('/trade/chart-orders'), enabled: page === 'market' && !!status.data, refetchInterval: 3500 })
  const [focusTime, setFocusTime] = useState<number>()
  const [playing, setPlaying] = useState(false)
  const [speed, setSpeed] = useState(4)
  const [busyReplay, setBusyReplay] = useState(false)
  const [error, setError] = useState('')
  const [dismissedAlert, setDismissedAlert] = useState('')
  const link = useMemo(chartLink, [])
  const layoutButton = useRef<HTMLButtonElement>(null)
  const layoutAnchor = useRef<HTMLDivElement>(null)
  const main = useRef<HTMLElement>(null)
  const focusPage = useRef(false)
  const chartGrid = useRef<HTMLDivElement>(null)
  const activeChart = workspace.charts.find(chart => chart.id === active) ?? workspace.charts[0]
  const visible = workspace.charts.slice(0, workspace.layout)
  const rendered = maximized ? visible.filter(chart => chart.id === maximized) : visible
  const marketCharts = workspace.charts.filter(chart => mirrorCodes[chart.id] || (page === 'market' && rendered.includes(chart)))
  const chartCount = rendered.length
  const savedHeight = workspace.chartHeights?.[chartCount]
  const chartHeight = savedHeight !== undefined && Number.isFinite(savedHeight) ? clampChartHeight(savedHeight) : undefined
  const sidebarHidden = hideRail || !!maximized
  const currentMode = status.data?.trading.mode ?? 'Research'
  const activeInstrument = instruments.data?.find(item => item.symbol === activeChart.symbol)
  const orderInstrument = instruments.data?.find(item => item.symbol === orderSymbol) ?? activeInstrument

  useEffect(() => {
    if (!saved.data || hydrated.current) return
    hydrated.current = true
    revision.current = saved.data.revision
    const source = saved.data.document
    const initial = source && [1, 2, 4].includes(source.layout) && source.charts?.length
      ? { ...defaults, ...source, charts: defaults.charts.map((chart, index) => ({ ...chart, ...source.charts[index] })) }
      : defaults
    desired.current = committed.current = initial
    setWorkspace(initial)
    setWorkspaceReady(true)
  }, [saved.data])

  async function flush() {
    if (!hydrated.current || saving.current || desired.current === committed.current) return
    saving.current = true
    setSaveState('Saving…')
    let failed = false
    try {
      while (desired.current !== committed.current) {
        const target = desired.current
        const result = await api<SavedWorkspace>('/workspace', 'PUT', { revision: revision.current, document: target })
        revision.current = result.revision
        committed.current = target
      }
      setSaveState('Saved locally')
    } catch (reason) {
      failed = true
      setSaveState('Workspace unsaved')
      setError(message(reason))
    } finally {
      saving.current = false
      if (!failed && desired.current !== committed.current) void flush()
    }
  }

  function update(change: (old: Workspace) => Workspace) {
    const next = change(desired.current)
    desired.current = next
    setWorkspace(next)
    void flush()
  }

  function patchChart(id: string, patch: Partial<ChartSettings>) {
    update(old => ({ ...old, charts: old.charts.map(chart => chart.id === id ? { ...chart, ...patch } :
      old.syncSymbol && patch.symbol ? { ...chart, symbol: patch.symbol, drawings: [] } : chart) }))
    if (patch.symbol || patch.timeframe) setFocusTime(undefined)
  }

  useEffect(() => {
    const available = instruments.data
    if (!workspaceReady || !available?.length || status.data?.source !== 'mt5' || !status.data.connected) return
    const old = desired.current
    if (old.charts.every(chart => available.some(item => item.symbol === chart.symbol))) return
    update(current => ({ ...current, charts: current.charts.map((chart, index) =>
      available.some(item => item.symbol === chart.symbol) ? chart : { ...chart, symbol: available[index % available.length].symbol, drawings: [] }) }))
  }, [workspaceReady, instruments.data, status.data?.source, status.data?.connected])

  function attach(attachment: Attachment, all: boolean) {
    const ids = new Set(all ? visible.map(item => item.id) : [active])
    update(old => ({ ...old, charts: old.charts.map(chart => ids.has(chart.id) ? {
      ...chart, attachments: [...chart.attachments, attachment],
    } : chart) }))
  }

  function attachToReplay(attachment: Attachment) {
    setReplayPreview(undefined)
    setReplay(old => old && { ...old, settings: { ...old.settings, attachments: [...old.settings.attachments, attachment] } })
  }

  function layout(count: number) {
    update(old => ({ ...old, layout: count }))
    if (!workspace.charts.slice(0, count).some(chart => chart.id === active)) setActive(workspace.charts[0].id)
    setMaximized('')
    setShowLayout(false)
    layoutButton.current?.focus()
  }

  function setChartHeight(height?: number) {
    if (height === chartHeight) return
    update(old => {
      const chartHeights = { ...old.chartHeights }
      if (height === undefined) delete chartHeights[chartCount]
      else chartHeights[chartCount] = height
      return { ...old, chartHeights }
    })
  }

  function showRoute(next: Route) {
    navigation.current += 1
    setRoute(next)
    setPlaying(false)
    setShowLayout(false)
    setShowIndicators(false)
    setShowReplayEditor(false)
    setShowOrderTicket(false)
    setReplayPreview(undefined)
    setError('')
    if (import.meta.env.MODE === 'mobile') main.current?.scrollTo({ top: 0, behavior: 'instant' })
    else window.scrollTo({ top: 0, behavior: motion() })
  }

  function go(next: Route) {
    const href = routeHref(next)
    if (href === location.pathname + location.search) return
    history.pushState(null, '', href)
    focusPage.current = true
    if (next.page === 'editor') setEditorOpened(true)
    showRoute(next)
  }

  useEffect(() => {
    const restore = () => {
      const next = readRoute()
      focusPage.current = true
      if (next.page === 'editor') setEditorOpened(true)
      showRoute(next)
    }
    window.addEventListener('popstate', restore)
    return () => window.removeEventListener('popstate', restore)
  }, [])

  useEffect(() => {
    if (!focusPage.current) return
    focusPage.current = false
    main.current?.focus({ preventScroll: true })
  }, [route])

  useEffect(() => {
    if (import.meta.env.MODE === 'mobile') postMobile({ type: 'route', path: location.pathname })
  }, [route])

  const source = status.data?.source
  const connected = status.data?.connected
  const mode = status.data?.trading.mode
  const armed = status.data?.trading.armed
  const accountType = status.data?.trading.account_type ?? status.data?.account_type
  const statusFailed = status.isError
  useEffect(() => {
    if (import.meta.env.MODE !== 'mobile') return
    if (statusFailed) postMobile({ type: 'connection-lost' })
    else if (source && mode && connected !== undefined && armed !== undefined)
      postMobile({ type: 'status', source, connected, mode, armed, accountType })
  }, [accountType, armed, connected, mode, source, statusFailed])

  useEffect(() => {
    if (page !== 'replay' || replay || !workspaceReady || !historical.data?.bars?.length) return
    const source = workspace.charts.find(item => item.id === route.chart) ?? activeChart
    setReplay(replayState(historical.data, source))
    setFocusTime(undefined)
  }, [page, replay, workspaceReady, historical.data, route.chart, workspace.charts, activeChart])

  function closeReplay() { go({ page: route.back ?? 'market' }) }

  async function openReplay() {
    const request = navigation.current
    setBusyReplay(true)
    setError('')
    try {
      const created = await api<Snapshot>('/snapshots', 'POST', { symbol: activeChart.symbol, timeframe: activeChart.timeframe,
        limit: 300, warmup: activeChart.timeframe === 'M5' ? 1505 : 120 })
      const snapshot = await api<Snapshot>('/snapshots/' + created.id + '?data=true')
      if (navigation.current !== request) return
      if (!snapshot.bars?.length) throw new Error('This snapshot has no bars to replay.')
      setReplay(replayState(snapshot, activeChart))
      setFocusTime(undefined)
      go({ page: 'replay', snapshot: snapshot.id, chart: activeChart.id })
    } catch (reason) { if (navigation.current === request) setError(message(reason)) }
    finally { setBusyReplay(false) }
  }

  useEffect(() => {
    if (!playing || !replay) return
    if (replay.head >= replay.bars.length - 1) { setPlaying(false); return }
    const timer = setTimeout(() => setReplay(old => old && { ...old, head: Math.min(old.head + 1, old.bars.length - 1) }), 1000 / speed)
    return () => clearTimeout(timer)
  }, [playing, replay, speed])

  useEffect(() => {
    function dismiss(event: KeyboardEvent) {
      if (event.key === 'Escape') {
        if (showLayout) layoutButton.current?.focus()
        if (maximized && !showLayout && !showIndicators && !showStatus && !showMode && !event.defaultPrevented) setMaximized('')
        setShowLayout(false)
        setShowStatus(false)
      }
    }
    window.addEventListener('keydown', dismiss)
    return () => window.removeEventListener('keydown', dismiss)
  }, [maximized, showIndicators, showLayout, showStatus, showMode])

  useEffect(() => {
    if (!showLayout) return
    function dismiss(event: PointerEvent) {
      if (event.target instanceof Node && !layoutAnchor.current?.contains(event.target)) setShowLayout(false)
    }
    document.addEventListener('pointerdown', dismiss)
    return () => document.removeEventListener('pointerdown', dismiss)
  }, [showLayout])

  async function focusTrade(snapshotSummary: Snapshot, time: number, layer: Overlay) {
    const request = navigation.current
    try {
      const snapshot = snapshotSummary.bars?.length ? snapshotSummary : await api<Snapshot>('/snapshots/' + snapshotSummary.id + '?data=true')
      if (navigation.current !== request) return
      if (!snapshot.bars?.length) throw new Error('The run snapshot has no bars.')
      setReplay(replayState(snapshot, activeChart, layer))
      setFocusTime(time)
      go({ page: 'replay', snapshot: snapshot.id, chart: activeChart.id, back: 'backtests' })
    } catch (reason) { if (navigation.current === request) setError(message(reason)) }
  }

  async function disarm() {
    setError('')
    await execution.update()
  }

  function openMode() { execution.clear(); setShowMode(true) }

  const replaySource = replay?.bars
  const replayHead = replay?.head
  const replayBars = useMemo(() => replaySource?.slice(0, (replayHead ?? 0) + 1), [replaySource, replayHead])
  const replayCutoff = replayBars?.at(-1)?.time
  const replayDraft = replayPreview?.snapshot === replay?.snapshot.id && replayPreview?.cutoff === replayCutoff
    ? replayPreview?.layer : undefined
  const fixture = status.data?.source === 'fixture'
  const alert = status.data?.trading.last_alert
  const modeCaption = status.data?.trading.demo_reconnecting ? 'Demo mode · Reconnecting' : status.data ? currentMode + ' mode' : 'Execution mode'
  const actionError = error || (!showMode && execution.error)

  return <div className={page === 'market' ? 'app-shell market-shell' : 'app-shell'}>
    <a className="skip-link" href="#market-workspace">Skip to main content</a>
    <header className="topbar">
      <a className="brand" href="/" aria-label="ChartFinance MT5 home" onClick={event => { if (event.ctrlKey || event.metaKey || event.shiftKey || event.altKey) return; event.preventDefault(); go({ page: 'market' }) }}><span className="brand-mark"><CandlestickChart size={20} strokeWidth={2.1} aria-hidden="true"/></span>
        <span>ChartFinance</span><span className="brand-tag">MT5</span></a>
      <div className="toolbar-spacer"/>
      <button className={'connection ' + (fixture || status.data?.connected ? 'healthy' : '')} onClick={() => setShowStatus(true)}>
        <span className="status-dot"/>{fixture ? 'Offline fixture' : status.data?.connected ? 'MT5 connected' : 'MT5 disconnected'}
      </button>
      <button className={'mode-badge mode-' + currentMode.toLowerCase()} onClick={openMode} disabled={!status.data || execution.pending}
        aria-haspopup="dialog" title="Change execution mode"><Shield size={15} aria-hidden="true"/>{modeCaption}<ChevronDown size={14} aria-hidden="true"/></button>
      <span className="sr-only" role="status">{status.data && `${currentMode} execution mode. Automation ${status.data.trading.demo_reconnecting ? 'paused' : status.data.trading.armed ? 'armed' : 'disarmed'}.`}</span>
      <div className="top-divider"/>
      <Clock/>
    </header>

    <div className="workspace-shell">
      <nav className="workspace-nav" aria-label="Pages">{navGroups.map(group => <div className="nav-group" key={group.label}>
        <span className="nav-label" aria-hidden="true">{group.label}</span>
        {group.items.map(({ page: target, label, icon: Icon }) => {
          if (import.meta.env.MODE === 'mobile' && target === 'analysis') return null
          const selected = page === target || page === 'replay' && target === (route.back ?? 'market') ||
            import.meta.env.MODE === 'mobile' && page === 'analysis' && target === 'market'
          return <a key={target} href={routeHref({ page: target })} className={selected ? 'is-active' : undefined}
            aria-current={selected ? page === target ? 'page' : 'location' : undefined}
            onClick={event => { if (event.ctrlKey || event.metaKey || event.shiftKey || event.altKey) return; event.preventDefault(); go({ page: target }) }}>
            <Icon size={17} aria-hidden="true"/>{import.meta.env.MODE === 'mobile' && target === 'market' ? 'Markets' : label}</a>
        })}
      </div>)}
      </nav>
    <main id="market-workspace" ref={main} className={page === 'market' ? 'market-page' : undefined} tabIndex={-1}>
    <div className={page === 'market' && chartHeight === undefined && chartCount < 4 ? 'workspace-stage fill-chart' : 'workspace-stage'}>
      <div className="work-heading">
        <div className="work-title"><h1>{page === 'market' ? 'Market workspace' : page === 'replay' ? 'Market replay' : menu.find(item => item.page === page)?.label}</h1>
          {page === 'market' && <div className="work-sub" role="status">{saveState === 'Saving…' ? <LoaderCircle size={13} aria-hidden="true"/> :
            saveState === 'Saved locally' ? <Check size={13} aria-hidden="true"/> : <CircleAlert className="save-error" size={13} aria-hidden="true"/>}{saveState}</div>}
          {(page === 'editor' || page === 'backtests') && <div className="work-sub">{activeChart.symbol} · {activeChart.timeframe}</div>}
        </div>
        {page === 'editor' && preview && <button className="button" onClick={() => go({ page: 'market' })}>View preview on chart</button>}
        {page === 'orders' && <button className={'button ' + (showOrderTicket ? 'active-button' : 'primary')}
          aria-expanded={showOrderTicket} aria-controls="orders-ticket" disabled={!workspaceReady || !status.data}
          onClick={() => { if (!showOrderTicket) setOrderSymbol(activeChart.symbol); setShowOrderTicket(!showOrderTicket) }}>
          {showOrderTicket ? <X size={16} aria-hidden="true"/> : <Plus size={16} aria-hidden="true"/>}
          {showOrderTicket ? 'Hide order ticket' : 'New order'}
        </button>}
        {page === 'replay' && <div className="workspace-actions">
          <button className="button" disabled={!replay} onClick={() => setShowIndicators(true)}><SlidersHorizontal size={16}/> Indicators</button>
          <button className="button" disabled={!replay} aria-expanded={showReplayEditor}
            onClick={() => { setPlaying(false); setEditorOpened(true); setShowReplayEditor(open => !open) }}>
            <Code2 size={16}/> Replay editor
          </button>
          <button className="button" onClick={closeReplay}><X size={16}/> Exit replay</button>
        </div>}
        {page === 'market' && <div className="workspace-actions">
          <button className="button" disabled={!workspaceReady} onClick={() => setShowIndicators(true)}><SlidersHorizontal size={16} aria-hidden="true"/> Indicators</button>
          <button className="button" disabled={busyReplay || !workspaceReady} onClick={openReplay} aria-busy={busyReplay}><History size={16} aria-hidden="true"/> {busyReplay ? 'Loading replay…' : 'Replay'}</button>
          {import.meta.env.MODE === 'mobile' && <button className="button" onClick={() => go({ page: 'analysis' })}>
            <FileChartColumn size={16} aria-hidden="true"/> Analysis</button>}
          <span className="workspace-action-divider" aria-hidden="true"/>
          <div className="layout-anchor" ref={layoutAnchor}>
            <button ref={layoutButton} className={'button ' + (showLayout ? 'active-button' : '')} onClick={() => setShowLayout(!showLayout)}
              aria-expanded={showLayout} aria-controls="market-layout-options" disabled={!workspaceReady}>
              <LayoutGrid size={15} aria-hidden="true"/> Layout <ChevronDown size={13} aria-hidden="true"/>
            </button>
            {showLayout && <div className="layout-popover" id="market-layout-options">
              <b>Chart layout</b><div className="layout-options">{[1, 2, 4].map(count => <button key={count} onClick={() => layout(count)}
                aria-label={'Layout ' + count + (count === 1 ? ' chart' : ' charts')} aria-pressed={workspace.layout === count} className={workspace.layout === count ? 'selected-control' : ''}>
                {count === 1 ? <Square size={19}/> : count === 2 ? <PanelRight size={19}/> : <Grid2X2 size={19}/>}<span>{count}</span></button>)}</div>
              <label><input type="checkbox" checked={workspace.sync} onChange={e => update(old => ({ ...old, sync: e.target.checked }))}/> Sync crosshair</label>
              <label><input type="checkbox" checked={workspace.syncTime} onChange={e => update(old => ({ ...old, syncTime: e.target.checked }))}/> Sync time range</label>
              <label><input type="checkbox" checked={workspace.syncSymbol} onChange={e => update(old => ({ ...old, syncSymbol: e.target.checked }))}/> Sync symbol</label>
              {!sidebarHidden && <label className="sidebar-width-control">Sidebar width<input type="range" min={280} max={420} step={10} value={workspace.sideWidth ?? 304} onChange={e => update(old => ({ ...old, sideWidth: Number(e.target.value) }))}/></label>}
              {chartCount === 4 && <label className="row-size-control">Top row size<input type="range" min={35} max={65} step={5} value={workspace.rowSplit ?? 50} onChange={e => update(old => ({ ...old, rowSplit: Number(e.target.value) }))}/></label>}
              <button className="button layout-reset" disabled={chartHeight === undefined} onClick={() => {
                setChartHeight()
                setShowLayout(false)
                layoutButton.current?.focus()
              }}><RotateCcw size={14} aria-hidden="true"/> Reset chart height</button>
            </div>}
          </div>
          <button className={'button side-toggle ' + (!sidebarHidden ? 'selected-control' : '')}
            aria-label={sidebarHidden ? 'Show sidebar' : 'Hide sidebar'} title={sidebarHidden ? 'Show sidebar' : 'Hide sidebar'}
            aria-expanded={!sidebarHidden} aria-controls="market-sidebar"
            onClick={() => { setMaximized(''); setHideRail(!sidebarHidden) }}>
            <PanelRight size={17} aria-hidden="true"/><span>Sidebar</span>
          </button>
          {(status.data?.trading.armed || currentMode !== 'Research') && <button className="button danger" disabled={execution.pending}
            onClick={disarm}><Shield size={15} aria-hidden="true"/> {execution.pending ? 'Stopping…' : 'Disarm'}</button>}
        </div>}
      </div>
      {(actionError || saved.error || status.error) && <div className="global-alert" role="alert">{actionError || message(saved.error ?? status.error)}
        {actionError && <button aria-label="Dismiss message" className="icon-button" onClick={() => { setError(''); execution.clear() }}><X size={15}/></button>}</div>}
      {alert && alert.id !== dismissedAlert && <div className="signal-notice" role="status"><Radio size={15}/>
        <strong>{alert.symbol} {alert.side.toUpperCase()}</strong><span>{alert.reason}</span>
        <button className="icon-button" aria-label="Dismiss signal alert" onClick={() => setDismissedAlert(alert.id)}><X size={15}/></button>
      </div>}
      {replay && <div className="replay-bar">
        <History size={16}/><strong>Replay</strong><span>{replay.snapshot.symbol} · {replay.snapshot.timeframe}</span>
        <button className="icon-button" aria-label={playing ? 'Pause replay' : 'Play replay'} onClick={() => setPlaying(!playing)} disabled={replay.head === replay.bars.length - 1}>{playing ? <Pause size={15}/> : <Play size={15}/>}</button>
        <button className="icon-button" aria-label="Step replay" onClick={() => setReplay({ ...replay, head: Math.min(replay.head + 1, replay.bars.length - 1) })}><SkipForward size={16}/></button>
        <button className="icon-button" aria-label="Reset replay" onClick={() => { setPlaying(false); setFocusTime(undefined); setReplay({ ...replay, head: replay.first }) }}><RotateCcw size={15}/></button>
        <select aria-label="Replay speed" value={speed} onChange={e => setSpeed(Number(e.target.value))}>{[1, 2, 4, 8, 16].map(x => <option key={x} value={x}>{x}×</option>)}</select>
        <input type="range" aria-label="Replay position" min={replay.first} max={replay.bars.length - 1} value={replay.head}
          onChange={e => { setPlaying(false); setFocusTime(undefined); setReplay({ ...replay, head: Number(e.target.value) }) }}/>
        <span className="mono">{stamp(replay.bars[replay.head].time)}</span>
      </div>}
      {(page === 'market' || marketCharts.length > 0) && <div className={'workspace-grid ' + (sidebarHidden ? 'wide' : '')}
        hidden={page !== 'market'} style={{ '--sidebar': (workspace.sideWidth ?? 304) + 'px' } as CSSProperties}>
        <div className="workspace-chart-area"
          style={{ '--custom-chart-height': chartHeight === undefined ? undefined : chartHeight + 'px',
            '--row': (workspace.rowSplit ?? 50) / 100 } as CSSProperties}>
          <div className={'charts layout-' + chartCount} ref={chartGrid}>
            {(workspaceReady ? marketCharts : []).map(chart => {
              const chartPreview = preview?.chart === chart.id && preview.symbol === chart.symbol &&
                preview.timeframe === chart.timeframe ? preview.layer : undefined
              return <PriceChart key={chart.id} settings={chart} instruments={instruments.data ?? []}
                hidden={page !== 'market' || !rendered.includes(chart)}
                active={page === 'market' && chart.id === active} compact={chartCount > 1} maximized={maximized === chart.id}
                select={() => setActive(chart.id)} toggleMaximize={() => setMaximized(maximized ? '' : chart.id)}
                resetChartHeight={() => setChartHeight()}
                change={patch => patchChart(chart.id, patch)} sync={workspace.sync} syncTime={workspace.syncTime} link={link}
                tradingMode={currentMode} positions={positions.data} chartOrders={chartOrders.data}
                mirrorCode={mirrorCodes[chart.id]}
                changeMirrorCode={code => setMirrorCodes(old => Object.values(old).includes(code)
                  ? old : { ...old, [chart.id]: code })}
                toggleMirror={() => {
                  const code = mirrorCodes[chart.id] ? '' : crypto.randomUUID().replaceAll('-', '')
                  setMirrorCodes(old => ({ ...old, [chart.id]: code }))
                }}
                overlay={chartPreview} draft={chartPreview ? preview?.draft : undefined}
                clearPreview={chartPreview ? () => setPreview(undefined) : undefined}/>
            })}
            {!workspaceReady && <div className="workspace-placeholder"><ScanLine size={28}/> Opening chart workspace…</div>}
          </div>
        </div>
        {!sidebarHidden && <aside className="side-panel" id="market-sidebar" aria-label="Workspace sidebar">
          <div className="rail-tabs">
            <button className={rail === 'watch' ? 'is-active' : ''} aria-pressed={rail === 'watch'} onClick={() => setRail('watch')}>Markets</button>
            <button className={rail === 'order' ? 'is-active' : ''} aria-pressed={rail === 'order'} onClick={() => setRail('order')}>Order ticket</button>
          </div>
          <div className="rail-content">
            {rail === 'watch' ? <Watchlist instruments={instruments.data ?? []} active={activeChart.symbol}
              pinned={workspace.watchlist} pick={symbol => patchChart(activeChart.id, { symbol, drawings: [] })}
              setPinned={watchlist => update(old => ({ ...old, watchlist }))}/> :
              <TradeTicket chart={activeChart} status={status.data?.trading} changeMode={openMode} instrument={activeInstrument}/>}
          </div>
        </aside>}
      </div>}
    </div>
      {page === 'market' && workspaceReady && <ChartResize key={chartCount} grid={chartGrid} height={chartHeight} save={setChartHeight}/>}
      {page === 'market' && <section className="dock panel" aria-labelledby="workspace-panel-title">
        <div className="dock-heading"><h2 id="workspace-panel-title">Workspace overview</h2></div>
        <Overview chart={activeChart} status={status.data} layout={workspace.layout}/>
      </section>}
      {page === 'replay' && (replay ? <div className="charts layout-1">
        <PriceChart key={replay.snapshot.id} settings={replay.settings} instruments={instruments.data ?? []}
          active compact={false} maximized={false} select={() => {}} tradingMode="Research"
          change={patch => setReplay(old => old && { ...old, settings: { ...old.settings, ...patch } })}
          sync={false} syncTime={false} link={link} replay={replayBars} snapshotId={replay.snapshot.id}
          replayConnection={replay.snapshot.connection_key}
          focusTime={focusTime} overlay={replayDraft ?? replay.layer}
          clearPreview={replayDraft ? () => setReplayPreview(undefined) : undefined}/>
      </div> : <div className="workspace-placeholder">{historical.isError ? message(historical.error) :
        !route.snapshot ? 'Open Replay from the Market workspace to choose a chart.' :
        historical.data && !historical.data.bars?.length ? 'This snapshot has no bars to replay.' : 'Loading replay…'}</div>)}
      <Suspense fallback={<p className="empty-small">Loading workspace…</p>}>
        {(editorOpened || page === 'editor') && <section className="panel"
          hidden={page !== 'editor' && !showReplayEditor} aria-label="Script editor"><Editor
          chart={replay?.settings ?? activeChart} chartCount={replay ? 1 : visible.length}
          snapshotId={replay?.snapshot.id} cutoff={replayCutoff}
          attach={replay ? attachToReplay : attach}
          preview={(layer, draft) => {
            if (replay && replayCutoff !== undefined) {
              setReplayPreview(layer && { snapshot: replay.snapshot.id, cutoff: replayCutoff, layer })
            } else {
              setPreview(layer && { chart: activeChart.id, symbol: activeChart.symbol, timeframe: activeChart.timeframe, layer, draft })
            }
          }}/></section>}
        {page === 'backtests' && <section className="panel"><Backtests chart={activeChart} onTrade={focusTrade}/></section>}
        {page === 'analysis' && workspaceReady && <Analysis initial={activeChart} instruments={instruments.data ?? []}/>}
        {page === 'orders' && <div className={'orders-workspace' + (showOrderTicket ? ' with-ticket' : '')}>
          {showOrderTicket && <aside className="panel" id="orders-ticket" aria-label="New order">
            <label className="trade-label order-instrument">Instrument
              <select value={orderInstrument?.symbol ?? activeChart.symbol} onChange={event => setOrderSymbol(event.currentTarget.value)}>
                {!orderInstrument && <option value={activeChart.symbol}>{activeChart.symbol}</option>}
                {instruments.data?.map(item => <option key={item.symbol} value={item.symbol}>{item.symbol}</option>)}
              </select>
            </label>
            <TradeTicket chart={{ ...activeChart, symbol: orderInstrument?.symbol ?? activeChart.symbol }}
              status={status.data?.trading} changeMode={openMode} instrument={orderInstrument}/>
          </aside>}
          <section className="panel" aria-label="Order activity"><Orders status={status.data?.trading}/></section>
        </div>}
        {page === 'signals' && <section className="panel"><Signals status={status.data?.trading}
          strategyChart={activeChart}/></section>}
      </Suspense>
      <footer className="app-footer"><span><Activity size={13} aria-hidden="true"/> Local workspace</span>
        <span><a href="https://www.tradingview.com/" target="_blank" rel="noreferrer">TradingView Lightweight Charts™</a> · Copyright © 2025 TradingView, Inc.</span></footer>
    </main>
    </div>
    {showIndicators && <IndicatorPicker chart={replay?.settings ?? activeChart} close={() => setShowIndicators(false)}
      attach={attachment => {
        if (replay) attachToReplay(attachment)
        else { setPreview(undefined); attach(attachment, false) }
      }}/>}
    {showStatus && <StatusPanel status={status.data} close={() => setShowStatus(false)}/>}
    {showMode && <ExecutionModeDialog status={status.data} action={execution} close={() => { execution.clear(); setShowMode(false) }}/>}
  </div>
}

