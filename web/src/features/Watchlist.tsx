import { useEffect, useRef, useState } from 'react'
import { useQuery } from '@tanstack/react-query'
import { Bookmark, Plus, Search, X } from 'lucide-react'
import { getBars, useSymbols } from './market'
import { signed, stamp, type Bar, type Instrument } from '../types'

const descriptions: Record<string, string> = { EURUSD: 'Euro / US Dollar', GBPUSD: 'British Pound / US Dollar',
  XAUUSD: 'Gold / US Dollar', USDJPY: 'US Dollar / Japanese Yen', BTCUSD: 'Bitcoin / US Dollar' }

function Sparkline({ bars }: { bars?: Bar[] }) {
  const canvas = useRef<HTMLCanvasElement>(null)
  useEffect(() => {
    const context = canvas.current?.getContext('2d')
    if (!context || !canvas.current) return
    const { width, height } = canvas.current
    context.clearRect(0, 0, width, height)
    if (!bars || bars.length < 2) return

    const closes = bars.map(bar => bar.close)
    const minimum = Math.min(...closes)
    const spread = Math.max(...closes) - minimum
    const points = closes.map((close, index) => [
      3 + index / (closes.length - 1) * (width - 6),
      spread ? height - 6 - ((close - minimum) / spread) * (height - 12) : height / 2,
    ])
    const color = closes.at(-1)! >= closes[0] ? '#67d2b4' : '#ed8b9a'
    const path = new Path2D()
    points.forEach(([x, y], index) => index ? path.lineTo(x, y) : path.moveTo(x, y))
    const fill = new Path2D(path)
    const gradient = context.createLinearGradient(0, 0, 0, height)
    gradient.addColorStop(0, color + '40')
    gradient.addColorStop(1, color + '00')
    fill.lineTo(width - 3, height)
    fill.lineTo(3, height)
    fill.closePath()
    context.fillStyle = gradient
    context.fill(fill)
    context.strokeStyle = color
    context.lineWidth = 2.4
    context.lineJoin = context.lineCap = 'round'
    context.stroke(path)
  }, [bars])
  return <canvas className="watch-spark" ref={canvas} width={104} height={44} aria-hidden="true"/>
}

function Quote({ instrument, active, onSelect }: { instrument: Instrument; active: boolean; onSelect: () => void }) {
  const { symbol, digits, description } = instrument
  const quote = useQuery({ queryKey: ['watch', symbol], queryFn: () => getBars(symbol, 'D1', 12),
    staleTime: 15_000, refetchInterval: 20_000 })
  const [previous, last] = quote.data?.bars.slice(-2) ?? []
  const current = last ?? previous
  const change = previous && last ? (last.close / previous.close - 1) * 100 : undefined
  return <button className={'watch-row ' + (active ? 'watch-active' : '')} onClick={onSelect} aria-pressed={active}
    title={current ? 'Daily bar · ' + stamp(current.time) : undefined}>
    <span className="instrument-id"><span className={'instrument-logo ' + symbol.slice(0, 3).toLowerCase()}
      aria-hidden="true">{symbol.slice(0, 2)}</span>
      <span><strong>{symbol}</strong><small>{descriptions[symbol] ?? description ?? 'Market instrument'}</small></span></span>
    <Sparkline bars={quote.data?.bars}/>
    <span className="watch-quote mono">
      <span>{current?.close.toFixed(digits) ?? '—'}</span>
      <span className={change === undefined ? 'muted' : change >= 0 ? 'positive' : 'negative'}>
        {change === undefined ? '—' : signed(change) + '%'}
      </span>
    </span>
  </button>
}

export function Watchlist({ instruments, active, pinned, pick, setPinned }: { instruments: Instrument[]; active: string;
  pinned?: string[]; pick: (symbol: string) => void; setPinned: (value: string[]) => void }) {
  const [editing, setEditing] = useState(false)
  const [filter, setFilter] = useState('')
  const candidates = useSymbols(filter)
  const pinnedSymbols = pinned ?? (['EURUSD', 'GBPUSD', 'XAUUSD', 'USDJPY'].filter(symbol => instruments.some(item => item.symbol === symbol)))
  const selected = instruments.find(item => item.symbol === active) ?? candidates.data?.find(item => item.symbol === active)
  const list = pinnedSymbols.length || pinned ? pinnedSymbols : instruments.slice(0, 6).map(item => item.symbol)
  const visible = Array.from(new Set([...list, active])).map(symbol => instruments.find(item => item.symbol === symbol))
    .filter((item): item is Instrument => !!item)

  return <>
    <div className="section-heading watch-heading"><h2><Bookmark size={16} aria-hidden="true"/> Watchlist</h2>
      <button className="icon-button" aria-label={editing ? 'Close watchlist editor' : 'Edit watchlist'}
        aria-expanded={editing} aria-controls="watchlist-edit" onClick={() => setEditing(!editing)}>
        {editing ? <X size={16}/> : <Plus size={17}/>}</button></div>
    {editing && <div className="symbol-search" id="watchlist-edit"><label><Search size={14} aria-hidden="true"/>
      <input autoFocus aria-label="Find a symbol" placeholder="Find a symbol…" value={filter} onChange={e => setFilter(e.target.value)}/></label>
      <div className="symbol-results">{candidates.data?.slice(0, 12).map(item => <button key={item.symbol} onClick={() =>
        setPinned(list.includes(item.symbol) ? list.filter(x => x !== item.symbol) : [...list, item.symbol])}>
        <span>{item.symbol}</span><span>{list.includes(item.symbol) ? 'Remove' : 'Add'}</span></button>)}</div></div>}
    <div className="watch-labels" aria-hidden="true"><span>Symbol</span><span title="Last 12 daily closes">Trend</span><span>Last / Day %</span></div>
    <div className="watch-rows">{visible.map(item => <Quote key={item.symbol} instrument={item}
      active={active === item.symbol} onSelect={() => pick(item.symbol)}/>)}
      {!visible.length && <p className="empty-small">Waiting for market symbols.</p>}</div>
    {selected && <div className="instrument-detail">
      <div className="section-heading"><h2>Instrument details</h2><span className="detail-symbol mono">{selected.symbol}</span></div>
      <dl>
        <div><dt>Contract size</dt><dd>{selected.contract_size.toLocaleString()}</dd></div>
        <div><dt>Price precision</dt><dd>{selected.digits} decimals</dd></div>
        <div><dt>Min. lots</dt><dd>{selected.volume_min}</dd></div>
        <div><dt>Lot step</dt><dd>{selected.volume_step}</dd></div>
      </dl>
    </div>}
  </>
}

