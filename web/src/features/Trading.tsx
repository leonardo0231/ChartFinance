import { useEffect, useRef, useState, type FormEvent } from 'react'
import { useQuery, useQueryClient } from '@tanstack/react-query'
import { ArrowDownLeft, ArrowUpRight, CircleStop, Clock3, ListOrdered, ShieldCheck, X } from 'lucide-react'
import { api, message } from '../api'
import { intervals, stamp, type ChartOrders, type ChartSettings, type Instrument, type PendingOrder, type Script, type Status, type TradePosition, type TradingStatus } from '../types'
import { useSymbols } from './market'
import './trading.css'

type Mode = 'Research' | 'Paper' | 'Demo' | 'Live'
type Side = 'buy' | 'sell'
type Quote = { time_msc?: number; bid: number | null; ask: number | null }
const changeLabels = { position_levels: 'Edit position SL/TP', pending_modify: 'Edit pending order', pending_cancel: 'Cancel pending order' }
const fieldLabels = { price: 'Order price', stop_limit: 'Stop-limit price', sl: 'Stop loss', tp: 'Take profit', expiration: 'Expiration' }
type ChangeField = keyof typeof fieldLabels
type Change = { operation: keyof typeof changeLabels; ticket: string; resolved: Partial<Record<ChangeField, number>> }
type Preview = { id: string; mode: string; expires_at: number; symbol: string; side: Side; lots: number;
  quote: Quote; estimated_margin: number | null; estimated_cost: number | null; estimated_currency?: string;
  position_ticket?: string | null; sl?: number | null; tp?: number | null; change?: Change }
type Order = { id: string; status: string; mode: string; symbol: string; side: Side; lots: number; fill_lots: number;
  reason?: string; fill_price?: number; created_at: number; submitted_at?: number; filled_at?: number; order_ticket?: string;
  deal_ticket?: string; position_ticket?: string; request_id?: string; retcode?: number; quote: Quote; close_ticket?: string; change?: Change }
type Signal = { id: string; symbol: string; timeframe: string; side: string; source?: string; reason: string; bar_time: number;
  created_at: number; disposition: string; order_status?: string; order_reason?: string; submitted_at?: number;
  fill_price?: number; fill_lots?: number; filled_at?: number; order_ticket?: string; deal_ticket?: string;
  payload?: { reference?: number; limit?: number; sl?: number; tp?: number; tp1?: number; breakeven?: boolean } }
type Deployment = { id: string; revision_id: string; symbol: string; timeframe: string; policy: string; lots: number;
  parameters: Record<string, string | number | boolean>; armed: boolean; expires_at: number | null; reason: string | null;
  chart_sources: string[]; chart_errors: string[]; last_evaluated_bar: number | null; mode?: string | null }
type Approval = { preview: Preview; requestKey: string; attempted?: boolean }
type StatusProps = { chart: ChartSettings; status: TradingStatus | undefined; changeMode: () => void; replaying?: boolean }

const activeModes = ['Research', 'Paper', 'Demo', 'Live'] as const
const real = (mode: string) => mode === 'Demo' || mode === 'Live'
const actionLabel = (side: Side) => side === 'buy' ? 'Buy' : 'Sell'
const money = (value: number | null | undefined, unit?: string) => value == null ? 'Unavailable' :
  `${value.toLocaleString(undefined, { maximumFractionDigits: 2, minimumFractionDigits: 2 })}${unit ? ` ${unit}` : ''}`
const price = (value: number | null | undefined, digits?: number) => value == null ? '—' :
  digits === undefined ? value.toLocaleString(undefined, { maximumFractionDigits: 8, useGrouping: false }) : value.toFixed(digits)
const badgeStyle = (state: string) => ['FILLED', 'APPLIED', 'ARMED', 'DISPLAYED'].includes(state) ? 'good' :
  ['REJECTED', 'CANCELED', 'EXPIRED', 'BLOCKED'].includes(state) ? 'bad' :
  ['PARTIAL', 'PLACED', 'UNKNOWN', 'SUBMITTING', 'QUEUED', 'ALERT'].includes(state) ? 'warn' : ''

function StateBadge({ value }: { value: string }) {
  return <span className={`trade-state ${badgeStyle(value)}`}>{value.replaceAll('_', ' ')}</span>
}

function useAction() {
  const client = useQueryClient()
  const inFlight = useRef(false)
  const [pending, setPending] = useState(false)
  const [error, setError] = useState('')
  const [notice, setNotice] = useState('')
  async function run<T>(operation: () => Promise<T>, success = ''): Promise<T | undefined> {
    if (inFlight.current) return undefined
    inFlight.current = true
    setPending(true)
    setError('')
    setNotice('')
    try {
      const result = await operation()
      setNotice(success)
      return result
    } catch (failure) {
      setError(message(failure))
      return undefined
    } finally {
      inFlight.current = false
      setPending(false)
    }
  }
  function refresh() {
    for (const key of ['status', 'orders', 'positions', 'chart-orders', 'signals', 'deployments']) {
      void client.invalidateQueries({ queryKey: [key] })
    }
  }
  function clear() { setError(''); setNotice('') }

  return { pending, error, notice, run, refresh, clear }
}

export function useExecutionMode() {
  const client = useQueryClient()
  const action = useAction()

  async function update(mode?: Mode, account?: string, confirmation?: string) {
    return action.run(async () => {
      const trading = mode ? await api<TradingStatus>('/trade/mode', 'POST', { mode, account, confirmation }) :
        await api<TradingStatus>('/trade/disarm', 'POST')
      await client.cancelQueries({ queryKey: ['status'] })
      client.setQueryData<Status>(['status'], old => old && { ...old, trading })
      action.refresh()
      return trading
    })
  }

  return { ...action, update }
}

const modeHelp: Record<Mode, string> = {
  Research: 'View markets, run backtests, and follow signals. Order submission is disabled.',
  Paper: 'Practice with simulated orders priced from the current feed.',
  Demo: 'Send orders to the connected MT5 Demo account. Automatic XAUUSD M15 execution uses Confluence limits only.',
  Live: 'Send orders with real funds through the connected MetaTrader 5 live account.',
}

export function ExecutionModeDialog({ status, close, action }: {
  status?: Status; close: () => void; action: ReturnType<typeof useExecutionMode>
}) {
  const dialog = useRef<HTMLDialogElement>(null)
  const trading = status?.trading
  const current = trading?.mode
  const [selection, setSelection] = useState<Mode>()
  const [account, setAccount] = useState('')
  const [confirmation, setConfirmation] = useState('')
  const next = selection ?? current
  const opener = useRef<HTMLElement>(null)
  useEffect(() => {
    opener.current = document.activeElement instanceof HTMLElement ? document.activeElement : null
    dialog.current?.showModal()
  }, [])

  function dismiss() {
    dialog.current?.close()
    close()
    requestAnimationFrame(() => opener.current?.focus({ preventScroll: true }))
  }

  function unavailable(mode: Mode) {
    if (mode === 'Research') return ''
    if (!status?.connected && status?.source !== 'fixture') return 'Connect a market source first.'
    if (!real(mode)) return ''
    if (!trading?.real_execution_enabled) return 'Broker orders are disabled by the service configuration.'
    if (mode === 'Live' && !trading.live_enabled) return 'Live trading is disabled by the service configuration.'
    if (trading.account_type !== mode) return `Connect an MT5 ${mode.toLowerCase()} account first.`
    return ''
  }

  async function apply(event: FormEvent) {
    event.preventDefault()
    if (!selection || selection === current || unavailable(selection)) return
    if (await action.update(selection, account, confirmation)) dismiss()
  }

  return <dialog ref={dialog} className="status-modal execution-dialog" aria-labelledby="execution-title"
    onCancel={event => { event.preventDefault(); if (!action.pending) dismiss() }}>
    <div className="section-heading"><h2 id="execution-title">Execution mode</h2>
      <button type="button" className="icon-button" aria-label="Close execution mode" disabled={action.pending} onClick={dismiss}><X size={18}/></button>
    </div>
    <form className="execution-form" onSubmit={apply} aria-busy={action.pending}>
      <fieldset className="mode-options" disabled={action.pending}>
        <legend className="sr-only">Select execution mode</legend>
        {activeModes.map(mode => {
          const reason = unavailable(mode)
          return <label key={mode} className="mode-option">
            <input type="radio" name="execution-mode" value={mode} checked={mode === next} disabled={!!reason && mode !== current}
              onChange={() => { setSelection(mode); setAccount(''); setConfirmation('') }}/>
            <span><strong>{mode}</strong>{mode === current && <span className="mode-current">Current</span>}
              <span className="mode-description">{modeHelp[mode]}</span>
              {reason && <span className="mode-unavailable">{reason}</span>}
            </span>
          </label>
        })}
      </fieldset>
      {selection && selection !== current && real(selection) && !unavailable(selection) && <div className="execution-fields">
        <label className="trade-label">MT5 login <span className="muted">{trading?.account}</span>
          <input autoComplete="off" inputMode="numeric" pattern="[0-9]+" required disabled={action.pending}
            value={account} onChange={event => setAccount(event.currentTarget.value)}/>
        </label>
        {selection === 'Live' && <label className="trade-label">Type ENABLE LIVE
          <input autoComplete="off" required disabled={action.pending} value={confirmation} onChange={event => setConfirmation(event.currentTarget.value)}/>
        </label>}
      </div>}
      {selection && selection !== current && <p className="mode-description">Changing modes disarms automation and cancels queued orders. Open positions remain open.</p>}
      <Feedback action={action}/>
      <div className="execution-actions">
        <button type="button" className="button" onClick={dismiss} disabled={action.pending}>Cancel</button>
        <button type="submit" className={`button ${next === 'Live' ? 'danger' : 'primary'}`}
          disabled={!selection || selection === current || !!unavailable(selection) || action.pending || selection === 'Live' && confirmation !== 'ENABLE LIVE'}>
          {action.pending ? 'Changing mode…' : next && next !== current ? `Use ${next} mode` : 'Apply mode'}
        </button>
      </div>
    </form>
  </dialog>
}

function Feedback({ action }: { action: ReturnType<typeof useAction> }) {
  return <>{action.error && <div className="trade-feedback error" role="alert">{action.error}</div>}
    {action.notice && <div className="trade-feedback success" role="status">{action.notice}</div>}</>
}

function ApprovalCard({ approval, digits, busy, onBack, onSubmit }: { approval: Approval; digits?: number; busy: boolean;
  onBack: () => void; onSubmit: () => void }) {
  const { preview } = approval
  const [now, setNow] = useState(Date.now() / 1000)
  useEffect(() => {
    const tick = window.setInterval(() => setNow(Date.now() / 1000), 250)
    return () => window.clearInterval(tick)
  }, [])
  const seconds = Math.max(0, Math.ceil(preview.expires_at - now))
  const quote = preview.side === 'buy' ? preview.quote.ask : preview.quote.bid
  const change = preview.change
  return <section className="trade-review" aria-label="Order preview">
    <div className="trade-review-head"><strong>{change ? changeLabels[change.operation] : preview.position_ticket ? 'Review close' : 'Review order'}</strong>
      <span className={`trade-expiry mono ${seconds < 5 ? 'negative' : 'muted'}`}><Clock3 size={13} /> {seconds ? `${seconds}s` : 'Expired'}</span>
    </div>
    {change ? <dl>
      <div><dt>{preview.mode} · {preview.symbol}</dt><dd className="mono">{change.ticket}</dd></div>
      {(Object.keys(change.resolved) as ChangeField[]).filter(field => change.resolved[field] || field === 'sl' || field === 'tp').map(field => {
        const value = change.resolved[field]!
        return <div key={field}><dt>{fieldLabels[field]}</dt><dd>{value === 0 ? 'None' : field === 'expiration' ? stamp(value) : price(value)}</dd></div>
      })}
    </dl> : <dl>
      <div><dt>{preview.mode} market order</dt><dd>{actionLabel(preview.side)} {preview.lots} lots</dd></div>
      <div><dt>{preview.symbol} {preview.side === 'buy' ? 'ask' : 'bid'}</dt><dd className="mono">{price(quote, digits)}</dd></div>
      {preview.position_ticket && <div><dt>Position</dt><dd className="mono">{preview.position_ticket.slice(0, 12)}</dd></div>}
      {preview.sl != null && <div><dt>Stop loss</dt><dd className="mono">{price(preview.sl, digits)}</dd></div>}
      {preview.tp != null && <div><dt>Take profit</dt><dd className="mono">{price(preview.tp, digits)}</dd></div>}
      <div><dt>Spread cost estimate</dt><dd>{money(preview.estimated_cost, preview.estimated_currency)}</dd></div>
      {real(preview.mode) && <div><dt>Margin estimate</dt><dd>{money(preview.estimated_margin, preview.estimated_currency)}</dd></div>}
    </dl>}
    <div className="trade-review-actions"><button className="button" type="button" onClick={onBack} disabled={busy}>Back</button>
      <button type="button" className={`button ${preview.mode === 'Live' ? 'danger' : 'primary'}`} disabled={busy || !seconds && !approval.attempted}
        onClick={onSubmit}>{busy ? 'Submitting…' : !seconds && approval.attempted ? 'Check submission' :
          change ? change.operation === 'pending_cancel' ? 'Confirm cancellation' : 'Confirm changes' :
          preview.position_ticket ? 'Confirm close' : `Confirm ${actionLabel(preview.side).toLowerCase()}`}</button></div>
  </section>
}

function ManualOrder({ chart, instrument, mode }: { chart: ChartSettings; instrument?: Instrument; mode: string }) {
  const action = useAction()
  const [side, setSide] = useState<Side>('buy')
  const [lots, setLots] = useState(String(instrument?.volume_min || 0.01))
  const [sl, setSl] = useState('')
  const [tp, setTp] = useState('')
  const [approval, setApproval] = useState<Approval>()

  async function review(event: FormEvent) {
    event.preventDefault()
    const preview = await action.run(() => api<Preview>('/trade/previews', 'POST', { symbol: chart.symbol, side,
      lots: Number(lots), sl: sl === '' ? null : Number(sl), tp: tp === '' ? null : Number(tp) }))
    if (preview) setApproval({ preview, requestKey: crypto.randomUUID() })
  }

  async function confirm() {
    if (!approval) return
    setApproval({ ...approval, attempted: true })
    const order = await action.run(() => api<Order>('/trade/intents', 'POST', { preview_id: approval.preview.id },
      { 'Idempotency-Key': approval.requestKey }), 'Order queued. Follow its status in Orders.')
    if (order) { setApproval(undefined); action.refresh() }
  }

  return <div className="trade-order-form">
    {approval ? <ApprovalCard approval={approval} digits={instrument?.digits} onBack={() => setApproval(undefined)}
      onSubmit={confirm} busy={action.pending} /> : <form onSubmit={review}>
      <div className="trade-side-switch" aria-label="Order side">
        <button type="button" onClick={() => setSide('buy')} aria-pressed={side === 'buy'} className="buy"><ArrowUpRight size={16} /> Buy</button>
        <button type="button" onClick={() => setSide('sell')} aria-pressed={side === 'sell'} className="sell"><ArrowDownLeft size={16} /> Sell</button>
      </div>
      <label className="trade-label">Volume <span className="muted">lots</span><input className="mono" type="number" required
        value={lots} onChange={e => setLots(e.currentTarget.value)} min={instrument?.volume_min ?? 0.01}
        max={Math.min(1, instrument?.volume_max ?? 1)} step={instrument?.volume_step ?? 0.01} /></label>
      <div className="trade-fields two">
        <label className="trade-label">Stop loss<input className="mono" type="number" step="any" min="0" placeholder="Optional" value={sl} onChange={e => setSl(e.currentTarget.value)} /></label>
        <label className="trade-label">Take profit<input className="mono" type="number" step="any" min="0" placeholder="Optional" value={tp} onChange={e => setTp(e.currentTarget.value)} /></label>
      </div>
      <button className="button primary trade-block" type="submit" disabled={action.pending}>{action.pending ? 'Checking order…' : 'Preview market order'}</button>
      {mode === 'Paper' && <span className="trade-hint muted">Fills use the available bid or ask.</span>}
    </form>}
    <Feedback action={action} />
  </div>
}

export function TradeTicket({ chart, status, instrument, changeMode, replaying = false }: StatusProps & { instrument?: Instrument }) {
  const mode = status?.mode || 'Research'
  const stop = useExecutionMode()

  return <section className="trade-ticket" aria-label="Order ticket">
    <header className="trade-ticket-heading"><span><ListOrdered size={16} /> <strong className="mono">{chart.symbol}</strong></span><StateBadge value={mode} /></header>
    <div className="trade-ticket-body">
      {!replaying && <button type="button" className="button trade-block" aria-haspopup="dialog" disabled={!status} onClick={changeMode}>Change execution mode</button>}
      {replaying || mode === 'Research' ? <div className="trade-ticket-note"><ShieldCheck size={17} /><span>{replaying ?
        'Replay uses historical prices. Exit replay to place an order at a current quote.' : 'Order submission is disabled.'}</span></div> :
        <ManualOrder key={`${mode}:${chart.symbol}:${instrument?.volume_min}`} chart={chart} instrument={instrument} mode={mode} />}
      {(mode !== 'Research' || status?.armed) && <button className="button danger trade-block" type="button" onClick={() => void stop.update()} disabled={stop.pending}>
        <CircleStop size={15} aria-hidden="true"/> {stop.pending ? 'Stopping…' : 'Emergency stop'}</button>}
      <Feedback action={stop} />
      {status?.reason && <p className="trade-status-reason muted">{status.reason}</p>}
    </div>
  </section>
}

function OrderDetails({ order, close }: { order: Order; close: () => void }) {
  return <section className="trade-detail" aria-label="Order details">
    <div className="trade-review-head"><strong>{order.symbol} · {actionLabel(order.side)} · {order.mode}</strong>
      <StateBadge value={order.status} /><button className="button" type="button" aria-label="Close order details" onClick={close}><X size={14} /></button></div>
    {order.reason && <div className="trade-detail-reason">{order.reason}</div>}
    <dl>
      <div><dt>Submitted</dt><dd>{order.submitted_at ? stamp(order.submitted_at) : '—'}</dd></div>
      <div><dt>Filled</dt><dd>{order.filled_at ? stamp(order.filled_at) : '—'}</dd></div>
      <div><dt>Order ticket</dt><dd className="mono">{order.order_ticket ?? '—'}</dd></div>
      <div><dt>Deal ticket</dt><dd className="mono">{order.deal_ticket ?? '—'}</dd></div>
      <div><dt>Position ticket</dt><dd className="mono">{order.position_ticket ?? order.close_ticket ?? '—'}</dd></div>
      <div><dt>MT5 result code</dt><dd className="mono">{order.retcode ?? '—'}</dd></div>
    </dl>
  </section>
}

function Positions({ positions, mode, replaying }: { positions: TradePosition[]; mode: string; replaying: boolean }) {
  const action = useAction()
  const [approval, setApproval] = useState<Approval>()

  const [edit, setEdit] = useState<TradePosition>()

  async function close(position: TradePosition) {
    const preview = await action.run(() => api<Preview>('/trade/previews', 'POST', { symbol: position.symbol,
      side: position.side === 'buy' ? 'sell' : 'buy', lots: position.lots, position_ticket: position.ticket }))
    if (preview) setApproval({ preview, requestKey: crypto.randomUUID() })
  }

  async function confirm() {
    if (!approval || replaying) return
    setApproval({ ...approval, attempted: true })
    const result = await action.run(() => api<Order>('/trade/intents', 'POST', { preview_id: approval.preview.id },
      { 'Idempotency-Key': approval.requestKey }), 'Position close queued.')
    if (result) { setApproval(undefined); action.refresh() }
  }

  return <section className="trade-dock-section">
    <header className="trade-section-head"><strong>Open positions</strong><span className="muted">{positions.length}</span></header>
    {positions.length ? <div className="table-scroll"><table className="trade-table"><thead><tr>
      <th>Symbol</th><th>Side</th><th>Lots</th><th>Entry</th><th>P/L</th><th>Mode</th><th>Action</th>
    </tr></thead><tbody>{positions.map(position => <tr key={position.ticket}>
      <td className="mono">{position.symbol}</td><td className={position.side === 'buy' ? 'positive' : 'negative'}>{actionLabel(position.side)}</td>
      <td className="mono">{position.lots}</td><td className="mono">{price(position.entry_price)}</td>
      <td className={`mono ${position.profit == null ? 'muted' : position.profit >= 0 ? 'positive' : 'negative'}`}>
        {position.profit == null ? '—' : money(position.profit, position.profit_currency)}</td>
      <td>{position.mode}</td><td>{real(mode) && <button type="button" className="button"
        disabled={replaying || position.mode !== mode || !!approval || !!edit || action.pending} onClick={() => setEdit(position)}>Edit SL/TP</button>}
        <button type="button" className="button" disabled={replaying || position.mode !== mode || !!approval || !!edit || action.pending}
        title={replaying ? 'Exit replay to close at a current quote' : undefined}
        onClick={() => close(position)} aria-label={`Close ${position.symbol} ${position.side} position`}>Close</button></td>
    </tr>)}</tbody></table></div> : <p className="trade-empty muted">No open positions.</p>}
    {approval && <ApprovalCard approval={approval} busy={action.pending} onBack={() => setApproval(undefined)} onSubmit={confirm} />}
    {edit && !replaying && <TradeChangeEditor trade={edit} operation="position_levels" onClose={() => setEdit(undefined)} />}
    <Feedback action={action} />
  </section>
}

function TradeChangeEditor({ trade, operation, onClose }: { trade: TradePosition | PendingOrder; operation: Change['operation']; onClose: () => void }) {
  const action = useAction()
  const [approval, setApproval] = useState<Approval>()
  const [fields, setFields] = useState(() => {
    const entries: Array<[ChangeField, number | null | undefined]> = [['sl', trade.sl], ['tp', trade.tp]]
    if ('price' in trade) {
      entries.unshift(['price', trade.price])
      if (trade.stop_limit) entries.push(['stop_limit', trade.stop_limit])
      if (trade.expiration) entries.push(['expiration', trade.expiration])
    }
    return entries.map(([field, value]) => {
      const initial = value ? field === 'expiration' ? new Date(value * 1000).toISOString().slice(0, 16) : String(value) : ''
      return { field, initial, value: initial }
    })
  })

  async function review(event: FormEvent) {
    event.preventDefault()
    const changes = operation === 'pending_cancel' ? {} : Object.fromEntries(fields.filter(item => item.value !== item.initial)
      .map(({ field, value }) => [field, value === '' ? null : field === 'expiration' ? Date.parse(value + 'Z') / 1000 : Number(value)]))
    const preview = await action.run(() => api<Preview>('/trade/previews', 'POST', { symbol: trade.symbol, ticket: trade.ticket, operation, ...changes }))
    if (preview) setApproval({ preview, requestKey: crypto.randomUUID() })
  }

  async function confirm() {
    if (!approval) return
    setApproval({ ...approval, attempted: true })
    const result = await action.run(() => api<Order>('/trade/intents', 'POST', { preview_id: approval.preview.id },
      { 'Idempotency-Key': approval.requestKey }))
    if (result) { action.refresh(); onClose() }
  }

  return <>
    {approval ? <ApprovalCard approval={approval} busy={action.pending} onBack={() => setApproval(undefined)} onSubmit={confirm} /> :
      <form className="trade-review" onSubmit={review} aria-label={changeLabels[operation]}>
        <div className="trade-review-head"><strong>{changeLabels[operation]} · {trade.symbol}</strong></div>
        {operation !== 'pending_cancel' && <div className="trade-fields two">
          {fields.map(({ field, value }) => <label key={field} className="trade-label">{fieldLabels[field]}{field === 'expiration' && ' (UTC)'}
            <input type={field === 'expiration' ? 'datetime-local' : 'number'} min={field === 'expiration' ? undefined : 0} step="any"
              required={field !== 'sl' && field !== 'tp'} placeholder="None" value={value}
              onChange={event => setFields(old => old.map(item => item.field === field ? { ...item, value: event.target.value } : item))} />
          </label>)}
        </div>}
        <div className="trade-review-actions"><button type="button" className="button" disabled={action.pending} onClick={onClose}>Back</button>
          <button className="button primary" type="submit" disabled={action.pending}>Review {operation === 'pending_cancel' ? 'cancellation' : 'changes'}</button></div>
      </form>}
    <Feedback action={action} />
  </>
}

function PendingOrders({ mode, replaying }: { mode: string; replaying: boolean }) {
  const query = useQuery({ queryKey: ['chart-orders', mode, 'pending'], queryFn: () => api<ChartOrders>('/trade/chart-orders'),
    refetchInterval: 2000 })
  const [edit, setEdit] = useState<{ trade: PendingOrder; operation: 'pending_modify' | 'pending_cancel' }>()
  return <section className="trade-dock-section">
    <header className="trade-section-head"><strong>Pending MT5 orders</strong></header>
    {query.isError && <p className="trade-feedback error" role="alert">{message(query.error)}</p>}
    {query.data?.pending.length ? <div className="table-scroll"><table className="trade-table">
      <thead><tr><th>Symbol</th><th>Type</th><th>Price</th><th>Lots</th><th>Action</th></tr></thead>
      <tbody>{query.data.pending.map(trade => <tr key={trade.ticket}>
        <td>{trade.symbol}</td><td>{trade.label}</td><td className="mono">{price(trade.price)}</td><td>{trade.lots}</td>
        <td><button type="button" className="button" disabled={replaying || !!edit} onClick={() => setEdit({ trade, operation: 'pending_modify' })}>Edit</button>
          <button type="button" className="button" disabled={replaying || !!edit} onClick={() => setEdit({ trade, operation: 'pending_cancel' })}>Cancel order</button></td>
      </tr>)}</tbody></table></div> : <p className="trade-empty muted">{query.isPending ? 'Loading pending orders…' : 'No pending orders.'}</p>}
    {edit && !replaying && <TradeChangeEditor {...edit} onClose={() => setEdit(undefined)} />}
  </section>
}

export function usePositions(status?: TradingStatus, enabled = true) {
  return useQuery({ queryKey: ['positions', status?.mode, status?.account], queryFn: () => api<TradePosition[]>('/trade/positions'),
    enabled: enabled && !!status, refetchInterval: 3500 })
}

export function Orders({ status, replaying = false }: { status?: TradingStatus; replaying?: boolean }) {
  const orders = useQuery({ queryKey: ['orders'], queryFn: () => api<Order[]>('/trade/intents'),
    refetchInterval: query => query.state.data?.some(row => ['QUEUED', 'VALIDATING', 'SUBMITTING', 'PLACED', 'PARTIAL'].includes(row.status)) ? 1000 : 4500 })
  const positions = usePositions(status)
  const [selection, setSelection] = useState('')
  const selectedOrder = orders.data?.find(row => row.id === selection)
  return <div className="trade-dock">
    <section className="trade-dock-section">
      <header className="trade-section-head"><strong>Order history</strong>
        <span className="muted">{status?.queue_depth ? `${status.queue_depth} queued` : status?.last_sync ? `Synced ${stamp(status.last_sync)}` : 'Local ledger'}</span></header>
      {orders.isError && <p className="trade-feedback error" role="alert">{message(orders.error)}</p>}
      {orders.data?.length ? <div className="table-scroll"><table className="trade-table"><thead><tr>
        <th>Created</th><th>Symbol</th><th>Side</th><th>Filled / lots</th><th>Fill price</th><th>Mode</th><th>Status</th><th>Details</th>
      </tr></thead><tbody>{orders.data.map(order => <tr key={order.id} className={order.id === selection ? 'trade-selected' : ''}>
        <td className="muted">{stamp(order.created_at)}</td><td className="mono">{order.symbol}</td>
        <td className={order.side === 'buy' ? 'positive' : 'negative'}>{order.change ? changeLabels[order.change.operation] : (order.close_ticket ? 'Close · ' : '') + actionLabel(order.side)}</td>
        <td className="mono">{order.change ? '—' : order.fill_lots + ' / ' + order.lots}</td><td className="mono">{price(order.fill_price)}</td>
        <td>{order.mode}</td><td><StateBadge value={order.status} /></td><td><button type="button" className="button"
          aria-expanded={selection === order.id} onClick={() => setSelection(selection === order.id ? '' : order.id)}>Details</button></td>
      </tr>)}</tbody></table></div> : <p className="trade-empty muted">{orders.isPending ? 'Loading orders…' : 'No orders submitted.'}</p>}
      {selectedOrder && <OrderDetails order={selectedOrder} close={() => setSelection('')} />}
    </section>
    {positions.isError && <p className="trade-feedback error" role="alert">{message(positions.error)}</p>}
    <Positions key={`${status?.mode}:${replaying}`} positions={positions.data || []} mode={status?.mode ?? 'Research'} replaying={replaying} />
    {status && real(status.mode) && <PendingOrders key={`${status.mode}:${status.account}`} mode={status.mode} replaying={replaying} />}
  </div>
}

const combinedStrategy = 'xauusd-m15-strategy'
const alertDuration = 7200

function SignalAuthorization({ status }: { status?: TradingStatus }) {
  const action = useAction()
  const client = useQueryClient()
  const script = useQuery({ queryKey: ['script', combinedStrategy], queryFn: () => api<Script>('/scripts/' + combinedStrategy) })
  const deployments = useQuery({ queryKey: ['deployments'], queryFn: () => api<Deployment[]>('/deployments'), refetchInterval: 5000 })
  const revision = script.data?.revisions?.find(item => item.id === script.data?.latest_revision)
  const settings = revision?.manifest.deployment
  const matching = deployments.data?.filter(item => item.parameters.combined === true &&
    script.data?.revisions?.some(candidate => candidate.id === item.revision_id &&
      candidate.manifest.deployment?.symbol === item.symbol && candidate.manifest.deployment?.timeframe === item.timeframe))
  const alert = matching?.find(item => item.policy === 'alert' && item.armed)
  const execution = matching?.find(item => item.policy === 'execute' && item.armed)
  const lastExecution = matching?.find(item => item.policy === 'execute')
  const error = script.error ?? deployments.error
  const loading = script.isPending || deployments.isPending
  async function start() {
    if (!revision || settings?.policy !== 'alert') return
    await action.run(async () => {
      const existing = matching?.find(item => item.policy === 'alert' && item.revision_id === revision.id)
      const deployment = existing ?? await api<Deployment>('/deployments', 'POST', {
        ...settings, revision_id: revision.id,
      })
      client.setQueryData<Deployment[]>(['deployments'], current =>
        [deployment, ...(current ?? []).filter(item => item.id !== deployment.id)])
      const armed = await api<Deployment>(`/deployments/${deployment.id}/arm`, 'POST', {
        seconds: alertDuration,
      })
      client.setQueryData<Deployment[]>(['deployments'], current =>
        current?.map(item => item.id === armed.id ? armed : item))
      action.refresh()
    }, 'Combined strategy alerts started.')
  }

  async function stop(deployment: Deployment) {
    await action.run(async () => {
      const stopped = await api<Deployment>(`/deployments/${deployment.id}/disarm`, 'POST')
      client.setQueryData<Deployment[]>(['deployments'], current =>
        current?.map(item => item.id === stopped.id ? stopped : item))
      action.refresh()
    }, 'Combined strategy alerts stopped.')
  }

  return <section className="trade-dock-section" aria-label="Combined strategy alerts">
    <header className="trade-section-head"><strong>{script.data?.title ?? 'XAUUSD M15 combined strategy'}</strong>
      <StateBadge value={alert ? 'ARMED' : 'ALERT ONLY'} /></header>
    <div className="trade-alert-controls">
      <div>
        <p className="trade-alert-summary">{alert?.expires_at ? `Alerts active until ${stamp(alert.expires_at)}` :
          `${settings?.symbol ?? 'XAUUSD'} · ${settings?.timeframe ?? 'M15'} · 2-hour alert session`}</p>
      </div>
      {alert ? <button type="button" className="button" onClick={() => void stop(alert)} disabled={action.pending}>Stop alerts</button> :
        <button type="button" className="button primary" onClick={() => void start()}
          disabled={action.pending || loading || !!error || settings?.policy !== 'alert'}>Start alerts</button>}
    </div>
    <header className="trade-section-head"><strong>MT5 Demo execution</strong>
      <StateBadge value={status?.demo_reconnecting ? 'PAUSED' : execution && status?.mode === 'Demo' ? 'ARMED' : 'DISARMED'} /></header>
    {execution && status?.mode === 'Demo' && !status.demo_reconnecting ? <div className="trade-alert-controls">
      <div>
        <p className="trade-alert-summary">{execution.chart_sources.join(', ')} · Active in Demo mode</p>
        <p className="trade-hint muted">{execution.last_evaluated_bar ?
          `Last evaluated candle ${stamp(execution.last_evaluated_bar)}` : 'Waiting for the next closed candle.'}</p>
        {execution.chart_errors.map((error, index) =>
          <p key={index} className="trade-feedback error" role="alert">{error}</p>)}
      </div>
    </div> : <>
      {status && !status.real_execution_enabled ? <p className="trade-hint muted">The service is running in read-only mode.</p> :
        status?.mode === 'Demo' ? <p className="trade-hint muted">{status.demo_reconnecting ? status.demo_automation_reason :
          status.demo_automation_reason || lastExecution?.reason}</p> :
          <p className="trade-hint muted">Demo starts Confluence limits only. Chart indicators do not place orders automatically.</p>}
    </>}
    {error && <p className="trade-feedback error" role="alert">{message(error)}</p>}
    {!loading && !error && !settings && <p className="trade-empty muted">A saved alert-only strategy revision is required.</p>}
    <Feedback action={action} />
  </section>
}

function signalSource(signal: Signal) {
  if (signal.source === 'demo-limit') return 'Confluence'
  if (signal.source?.startsWith('price-action:')) return 'Price Action'
  if (signal.source?.startsWith('smart-zones:')) return 'Smart Zones'
  return 'Strategy'
}

function SignalLevels({ payload, source }: Pick<Signal, 'payload' | 'source'>) {
  if (!payload || [payload.limit, payload.sl, payload.tp1, payload.tp].every(value => value == null)) return <>—</>
  const levels = [['Reference', payload.reference], ['Limit', payload.limit], ['Stop', payload.sl], ['TP1', payload.tp1], ['TP2', payload.tp]] as const
  return <div className="trade-alert-levels">
    <dl>{levels.map(([label, value]) => value == null ? null : <div key={label}><dt>{label}</dt>
      <dd className="mono">{price(value)}</dd></div>)}</dl>
    {payload.breakeven && payload.tp1 != null && <span className="muted">{source === 'demo-limit' ?
      'Demo uses a fixed stop and final target' : 'Move stop to entry at TP1'}</span>}
  </div>
}

function StrategyAutomation({ status, chart }: { status?: TradingStatus; chart?: ChartSettings }) {
  const action = useAction()
  const client = useQueryClient()
  const instruments = useSymbols()
  const scripts = useQuery({ queryKey: ['scripts'], queryFn: () => api<Script[]>('/scripts'),
    select: items => items.filter(item => item.kind === 'strategy' && item.latest_revision && item.id !== combinedStrategy) })
  const special = useQuery({ queryKey: ['script', combinedStrategy], queryFn: () => api<Script>('/scripts/' + combinedStrategy) })
  const deployments = useQuery({ queryKey: ['deployments'], queryFn: () => api<Deployment[]>('/deployments'), refetchInterval: 5000 })
  const [scriptId, setScriptId] = useState('')
  const script = scripts.data?.find(item => item.id === scriptId)
  const details = useQuery({ queryKey: ['script', script?.id], queryFn: () => api<Script>('/scripts/' + encodeURIComponent(script!.id)), enabled: !!script })
  const available = details.data?.revisions?.filter(item => !item.manifest.deployment &&
    (!item.manifest.events || item.manifest.events.includes('on_bar'))) ?? []
  const [revisionId, setRevisionId] = useState('')
  const revision = available.find(item => item.id === revisionId) ?? available[0]
  const [symbol, setSymbol] = useState('')
  const [timeframe, setTimeframe] = useState('')
  const [policy, setPolicy] = useState('display')
  const [lots, setLots] = useState('')
  const [parameters, setParameters] = useState('{}')
  const [authorizing, setAuthorizing] = useState('')
  const excluded = special.data?.revisions?.map(item => item.id) ?? []
  const saved = deployments.data?.filter(item => !excluded.includes(item.revision_id))
  const market = symbol || chart?.symbol || instruments.data?.[0]?.symbol || ''
  const frame = timeframe || chart?.timeframe || 'M15'
  const instrument = instruments.data?.find(item => item.symbol === market)
  const error = scripts.error ?? details.error ?? deployments.error ?? instruments.error ?? special.error

  async function save(deployment: Deployment) {
    await client.cancelQueries({ queryKey: ['deployments'] })
    client.setQueryData<Deployment[]>(['deployments'], current =>
      [deployment, ...(current ?? []).filter(item => item.id !== deployment.id)])
    action.refresh()
  }

  async function create(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    if (!revision || !market) return
    await action.run(async () => {
      const overrides: unknown = JSON.parse(parameters || '{}')
      if (!overrides || typeof overrides !== 'object' || Array.isArray(overrides) ||
          Object.values(overrides).some(value => !['string', 'number', 'boolean'].includes(typeof value)))
        throw new Error('Enter a JSON object with numeric, text, or Boolean values.')
      const deployment = await api<Deployment>('/deployments', 'POST', { revision_id: revision.id, symbol: market,
        timeframe: frame, policy, parameters: overrides, ...(lots ? { lots: Number(lots) } : {}) })
      await save(deployment)
      setAuthorizing(deployment.id)
    }, 'Deployment saved.')
  }

  async function arm(event: FormEvent<HTMLFormElement>, deployment: Deployment) {
    event.preventDefault()
    const values = new FormData(event.currentTarget)
    const authorization = { seconds: Number(values.get('seconds')), max_lots: deployment.lots,
      ...(deployment.policy === 'execute' ? {
        account: values.get('account'), confirmation: values.get('confirmation'),
        max_exposure: Number(values.get('max_exposure')), max_orders: Number(values.get('max_orders')),
        max_loss: Number(values.get('max_loss')),
      } : {}) }
    const active = await action.run(() => api<Deployment>(`/deployments/${deployment.id}/arm`, 'POST', authorization), 'Strategy armed.')
    if (active) { await save(active); setAuthorizing('') }
  }

  async function stop(deployment: Deployment) {
    const stopped = await action.run(() => api<Deployment>(`/deployments/${deployment.id}/disarm`, 'POST'), 'Strategy disarmed.')
    if (stopped) await save(stopped)
  }

  return <section className="trade-dock-section strategy-automation" aria-label="Strategy automation">
    <header className="trade-section-head"><strong>Strategy automation</strong></header>
    <details className="strategy-create">
      <summary>New deployment</summary>
      <form className="trade-mode-form" onSubmit={create}>
        <div className="trade-fields two">
          <label className="trade-label">Strategy<select aria-label="Strategy" required value={script?.id ?? ''} onChange={event => {
            setScriptId(event.currentTarget.value); setRevisionId(''); setParameters('{}')
          }}><option value="">Select strategy</option>{scripts.data?.map(item => <option key={item.id} value={item.id}>{item.title}</option>)}</select></label>
          <label className="trade-label">Revision<select aria-label="Revision" required value={revision?.id ?? ''} onChange={event => {
            setRevisionId(event.currentTarget.value); setParameters('{}')
          }}><option value="">{details.isFetching ? 'Loading…' : 'Choose a revision'}</option>
            {available.map(item => <option key={item.id} value={item.id}>Revision {item.number}</option>)}</select></label>
          <label className="trade-label">Symbol<select aria-label="Symbol" required value={market} onChange={event => { setSymbol(event.currentTarget.value); setLots('') }}>
            {!instruments.data?.some(item => item.symbol === market) && <option value={market}>{market || 'Choose a symbol'}</option>}
            {instruments.data?.map(item => <option key={item.symbol}>{item.symbol}</option>)}</select></label>
          <label className="trade-label">Timeframe<select aria-label="Timeframe" value={frame} onChange={event => setTimeframe(event.currentTarget.value)}>
            {intervals.map(item => <option key={item}>{item}</option>)}</select></label>
          <label className="trade-label">Policy<select aria-label="Policy" value={policy} onChange={event => setPolicy(event.currentTarget.value)}>
            <option value="display">Display signals</option><option value="alert">Send alerts</option><option value="execute">Execute trades</option>
          </select></label>
          <label className="trade-label">Lots<input type="number" inputMode="decimal" step="any" min={instrument?.volume_min}
            max={Math.min(1, instrument?.volume_max ?? 1)} placeholder={String(instrument?.volume_min ?? '')}
            value={lots} onChange={event => setLots(event.currentTarget.value)}/></label>
        </div>
        {revision && <label className="trade-label">Parameter overrides (JSON)
          <textarea rows={2} spellCheck={false} value={parameters} onChange={event => setParameters(event.currentTarget.value)}/>
          <span className="trade-hint muted">Empty object uses the saved strategy defaults.</span>
        </label>}
        {script && details.isSuccess && !available.length && <p className="trade-hint muted">Save a strategy revision with an on_bar handler in Editor.</p>}
        <button className="button primary" disabled={action.pending || !revision || !market} type="submit">Save deployment</button>
      </form>
    </details>
    {error && <p className="trade-feedback error" role="alert">{message(error)}</p>}
    {!deployments.isPending && !error && !saved?.length && <p className="trade-empty muted">No saved strategy deployments.</p>}
    {saved?.map(deployment => {
      const execute = deployment.policy === 'execute'
      const mode = status?.mode ?? 'Research'
      const confirmation = `ARM ${mode.toUpperCase()}`
      const canArm = !execute || (mode === 'Paper' || (real(mode) && status?.real_execution_enabled))
      return <article key={deployment.id} className="strategy-deployment">
        <div className="trade-section-head"><strong>{deployment.symbol} · {deployment.timeframe}</strong>
          <StateBadge value={deployment.armed ? 'ARMED' : 'DISARMED'}/></div>
        <p className="trade-hint muted">{deployment.policy} · {deployment.lots} lots · Revision <code>{deployment.revision_id.slice(0, 8)}</code></p>
        {deployment.expires_at && <p className="trade-hint muted">{deployment.mode} until {stamp(deployment.expires_at)}</p>}
        {deployment.last_evaluated_bar && <p className="trade-hint muted">Last evaluated {stamp(deployment.last_evaluated_bar)}</p>}
        {deployment.reason && <p className="trade-hint muted">{deployment.reason}</p>}
        {deployment.armed ? <button className="button danger" disabled={action.pending} onClick={() => void stop(deployment)}>Disarm strategy</button> :
          <button className="button" aria-expanded={authorizing === deployment.id} disabled={action.pending} onClick={() => {
            action.clear(); setAuthorizing(authorizing === deployment.id ? '' : deployment.id)
          }}>{authorizing === deployment.id ? 'Close authorization' : 'Review authorization'}</button>}
        {!deployment.armed && authorizing === deployment.id && <form className="trade-mode-form" key={mode} onSubmit={event => void arm(event, deployment)}>
          {execute && <p className="trade-hint muted">{canArm ? `Orders from this strategy use ${mode} execution.` : 'Choose an available execution mode in the header.'}</p>}
          <label className="trade-label">Authorization duration<select name="seconds" defaultValue="900">
            <option value="900">15 minutes</option><option value="1800">30 minutes</option><option value="3600">1 hour</option><option value="7200">2 hours</option>
          </select></label>
          {execute && canArm && <div className="trade-fields two">
            <label className="trade-label">Max exposure (lots)<input name="max_exposure" required type="number" min={deployment.lots} max={2} step="any" defaultValue={2}/></label>
            <label className="trade-label">Max orders<input name="max_orders" required type="number" min={1} max={20} defaultValue={20}/></label>
            <label className="trade-label">Max daily loss<input name="max_loss" required type="number" min={.01} max={100} step="any" defaultValue={100}/></label>
            {real(mode) && <>
              <label className="trade-label">Full MT5 login<input name="account" type="text" required inputMode="numeric" pattern="[0-9]+" autoComplete="off"/></label>
              <label className="trade-label">Type {confirmation}<input name="confirmation" required pattern={confirmation} autoComplete="off"/></label>
            </>}
          </div>}
          <button className="button primary" type="submit" disabled={action.pending || !canArm}>{execute ? `Arm ${mode} execution` : 'Arm strategy'}</button>
        </form>}
      </article>
    })}
    <Feedback action={action}/>
  </section>
}

export function Signals({ status, strategyChart }: { status?: TradingStatus; strategyChart?: ChartSettings }) {
  const query = useQuery({ queryKey: ['signals'], queryFn: () => api<Signal[]>('/signals'), refetchInterval: 2500 })
  return <div className="trade-dock"><SignalAuthorization status={status} />
    {import.meta.env.MODE === 'mobile' && <StrategyAutomation status={status} chart={strategyChart}/>}
    <section className="trade-dock-section"><header className="trade-section-head"><strong>Closed-candle signals</strong></header>
    {query.isError && <p className="trade-feedback error" role="alert">{message(query.error)}</p>}
    {query.data?.length ? <div className="table-scroll"><table className="trade-table"><thead><tr>
      <th>Bar time</th><th>Instrument</th><th>Signal</th><th>Reason</th><th>Proposed levels</th><th>Disposition</th><th>Submitted</th><th>Fill</th>
    </tr></thead><tbody>{query.data.map(signal => <tr key={signal.id}>
      <td className="muted">{stamp(signal.bar_time)}</td><td className="mono">{signal.symbol} · {signal.timeframe}</td>
      <td className={signal.side === 'buy' ? 'positive' : signal.side === 'sell' ? 'negative' : ''}>
        {signal.side.toUpperCase()}{signal.side === 'cancel' || signal.payload?.limit != null ? ' LIMIT' : ' MARKET'}
        <div className="muted">{signalSource(signal)}</div></td>
      <td className="trade-row-reason" title={signal.reason}>{signal.reason}</td>
      <td><SignalLevels payload={signal.payload} source={signal.source} /></td>
      <td><StateBadge value={signal.order_status || signal.disposition} />
        {signal.order_reason && (signal.order_status === 'REJECTED' || signal.disposition === 'BLOCKED') &&
          <div className="muted">{signal.order_reason}</div>}
        {signal.order_ticket && <div className="muted mono">Order {signal.order_ticket}</div>}
        {signal.deal_ticket && <div className="muted mono">Deal {signal.deal_ticket}</div>}</td>
      <td className="muted">{signal.submitted_at ? stamp(signal.submitted_at) : '—'}</td>
      <td className="mono" title={signal.filled_at ? stamp(signal.filled_at) : undefined}>{signal.fill_lots ? `${signal.fill_lots} @ ${price(signal.fill_price)}` : '—'}</td>
    </tr>)}</tbody></table></div> : <p className="trade-empty muted">{query.isPending ? 'Loading signals…' : 'No signals recorded yet.'}</p>}
  </section></div>
}
