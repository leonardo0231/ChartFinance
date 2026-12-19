import type { PineAttachment } from './features/pine/PineTypes'

export const intervals = ['M1', 'M5', 'M15', 'M30', 'H1', 'H4', 'D1']
export const intervalSeconds: Record<string, number> = { M1: 60, M5: 300, M15: 900, M30: 1800, H1: 3600, H4: 14400, D1: 86400 }
export const chartTypes = ['Candles', 'Bars', 'Line', 'Area', 'Baseline', 'Heikin-Ashi'] as const
export type ChartType = typeof chartTypes[number]
export type Bar = {
  time: number; open: number; high: number; low: number; close: number;
  tick_volume: number; real_volume: number; spread_points: number; is_closed: boolean; revision: number
}
export type BarPage = { bars: Bar[]; next_cursor?: string | number | null; connection_key: string;
  coverage?: Record<string, unknown>; watermark?: number; stream_id?: string | null }
export type Instrument = { symbol: string; description?: string; digits: number; point: number;
  volume_min: number; volume_max: number; volume_step: number; contract_size: number }
export type Point = { time: number; value: number }
export type Plot = { id: string; kind: string; target: string; color?: string; title?: string; width?: 1 | 2 | 3 | 4; visible?: boolean; price_labels?: boolean; line_breaks?: boolean; points: Array<{ time: number; value: number | null }> }
export type Signal = { time: number; side: string; reason: string; sl?: number; tp?: number; limit?: number }
export type ZoneStats = {
  side: 'support' | 'resistance'; touches: number; samples: number; scope: 'zone' | 'side'; horizon: number;
  bounce: number | null; break: number | null; unresolved: number | null; active: boolean;
}
export type IndicatorVisual = { id: string; time: number; color: string; text: string } & (
  { kind: 'zone'; start: number; end: number; top: number; bottom: number; stats?: ZoneStats } |
  { kind: 'segment'; start: number; end: number; first: number; last: number; width: number } |
  { kind: 'shape'; style: string; location: 'abovebar' | 'belowbar'; size: 'tiny' | 'small' }
)
type ResearchValue = string | number | boolean | null
export type IndicatorResearch = {
  records: Array<{ time: number; event: string; fields: Record<string, ResearchValue> }>;
  market: Record<string, ResearchValue> | null; parameters: Record<string, ResearchValue>;
  snapshot_id: string | null; first_closed_bar: number; last_closed_bar: number; emit_from: number | null
}
export type Overlay = { plots: Plot[]; signals: Signal[]; markers?: Array<Point & { text: string; color: string; atPrice?: boolean }>; provisional?: boolean;
  visuals?: IndicatorVisual[]; diagnostics?: Diagnostic[] }
export type Attachment = { id?: string; revision_id: string; title?: string; parameters?: Record<string, unknown> } | PineAttachment
export type DraftPreview = { script_id: string; source: string; parameters: Record<string, unknown> }
export type Drawing = { id: string; kind: 'horizontal' | 'trend'; a: Point; b?: Point; locked?: boolean }
export type ChartSettings = {
  id: string; symbol: string; timeframe: string; type: ChartType; logarithmic: boolean;
  drawings: Drawing[]; attachments: Attachment[]; compare?: string;
}
export type Workspace = { layout: number; sync: boolean; syncTime: boolean; syncSymbol: boolean;
  charts: ChartSettings[]; watchlist?: string[]; sideWidth?: number; rowSplit?: number;
  chartHeights?: Record<number, number> }
export type TradingStatus = { mode: string; armed: boolean; account_type?: string; account?: string;
  demo_reconnecting?: boolean; demo_automation_reason?: string;
  queue_depth?: number; reason?: string; last_sync?: number; real_execution_enabled?: boolean; live_enabled?: boolean; last_alert?: { id: string; symbol: string; side: string; reason: string } }
export type TradePosition = { ticket: string; symbol: string; side: 'buy' | 'sell'; lots: number; entry_price: number;
  sl?: number | null; tp?: number | null; profit?: number; mode: string; profit_currency?: string }
export type PendingOrder = { ticket: string; symbol: string; label: string; side: 'buy' | 'sell'; price: number;
    lots: number; sl?: number | null; tp?: number | null; stop_limit?: number | null; expiration?: number | null }
export type ChartOrders = {
  pending: PendingOrder[];
  fills: Array<{ symbol: string; side: 'buy' | 'sell'; time: number; price: number; lots: number; closing: boolean }>;
}
export type Status = { source: string; connected: boolean; account_type?: string; account?: string;
  last_quote?: number; connection_key?: string; trading: TradingStatus; [key: string]: unknown }
export type Script = { id: string; title: string; kind: 'indicator' | 'strategy'; source: string; latest_revision: string | null;
  revisions?: Revision[] }
export type ParameterSpec = { title?: string; type: string; default: number | boolean | string; min?: number | null; max?: number | null; choices?: string[] }
export type ScriptManifest = { parameters?: Record<string, ParameterSpec>; warmup_bars?: number; tick_only?: boolean; events?: string[];
  deployment?: { policy: 'alert'; symbol: string; timeframe: string; parameters: Record<string, string | number | boolean> } }
export type Revision = { id: string; number: number; source: string; sha256: string; manifest: ScriptManifest }
export type Diagnostic = { line: number; column: number; severity: string; message: string }
export type Snapshot = { id: string; symbol: string; timeframe: string; from: number; to: number;
  bar_count: number; tick_count: number; sha256: string; bars?: Bar[]; coverage: Record<string, unknown>;
  connection_key?: string }
export type Run = { id: string; snapshot_id: string; revision_id: string; status: string; progress: number;
  error?: unknown; result?: { metrics: Record<string, unknown>; equity: Array<Point & { drawdown: number }>;
    trades: Record<string, unknown>[]; markers?: Array<{ time: number; side?: string; type?: string; label?: string }>;
    signals: Signal[]; metadata: Record<string, unknown> } }

export const defaults: Workspace = {
  layout: 1, sync: true, syncTime: false, syncSymbol: false,
  charts: ['EURUSD', 'GBPUSD', 'XAUUSD', 'USDJPY'].map((symbol, i) => ({
    id: String(i + 1), symbol, timeframe: 'H1', type: 'Candles', logarithmic: false, drawings: [], attachments: [],
  })),
}

export const stamp = (time: number) =>
  new Intl.DateTimeFormat('en-GB', { timeZone: 'UTC', day: '2-digit', month: 'short', hour: '2-digit',
    minute: '2-digit', hourCycle: 'h23' }).format(time * 1000) + ' UTC'

export const signed = (value: number, digits = 2) => (value >= 0 ? '+' : '') + value.toFixed(digits)
