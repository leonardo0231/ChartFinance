import { scripts } from '../../../../examples/pine-sources.mjs'

export const pineScripts = scripts

export type PineValue = string | number | boolean
export type PineValues = Record<string, PineValue>
export type PineAttachment = {
  id: string; pine_id: string; title: string; parameters?: PineValues; properties?: PineValues
}

export type PineField = {
  key: string; title: string; type: string; defaultValue?: PineValue; group?: string
  options?: PineValue[]; min?: number; max?: number; step?: number
}
export type PineSchema = { inputs: PineField[]; properties: PineField[] }
export type Kline = { openTime: number; closeTime: number; open: number; high: number; low: number; close: number; volume: number }

export type PineRun = {
  symbol: string; timeframe: string; bars: Kline[]; attachment: PineAttachment
  tickSize: number; digits: number
}

type PlotOptions = {
  color?: string | null; display?: string; offset?: number; linewidth?: number; style?: string;
  location?: string; size?: string; shape?: string; text?: string; textcolor?: string;
}
export type PinePlot = {
  options: PlotOptions
  data: Array<{ time: number; value: unknown; options?: PlotOptions }>
}
export type Paint = {
  at: number; color: string
}
export type PineCurve = {
  width: number; points: Array<{ at: number; price: number | null; color?: string }>
}
export type PineShape = Paint & {
  above: boolean; triangle: boolean; size: string; text?: string; textColor?: string; price?: number
}
export type PineBox = {
  left: number; right: number; top: number; bottom: number; extend: string
  bgcolor: string; border_color: string; border_width: number; border_style: string
  _deleted?: boolean
}
export type PineLine = {
  x1: number; x2: number; y1: number; y2: number; extend: string
  color: string; style: string; width: number; _deleted?: boolean
}
export type PineLabel = {
  x: number; y: number; color: string; text: string; textcolor: string; style: string
  size: string; _deleted?: boolean
}
export type PineCell = {
  text: string; text_color: string; text_size: string; bgcolor: string; _merged?: boolean
}
export type PineTable = {
  position: string; columns: number; rows: number; bgcolor: string; frame_color: string; frame_width: number
  border_color: string; border_width: number; cells: Array<Array<PineCell | undefined>>;
  merges: Array<{ startCol: number; startRow: number; endCol: number; endRow: number }>; _deleted?: boolean
}
export type PineScene = {
  bars: Array<{ time: number; high: number; low: number }>
  backgrounds: Paint[]; curves: PineCurve[]; shapes: PineShape[];
  boxes: PineBox[]; lines: PineLine[]; labels: PineLabel[]; tables: PineTable[]
}

export type PineRequest =
  | { kind: 'schema'; id: number; script: string }
  | { kind: 'run'; id: number; run: PineRun }
  | { kind: 'cancel'; id: number }
  | { kind: 'market'; id: number; timeframe: string; bars?: Kline[]; error?: string }
export type PineResponse =
  | { kind: 'schema'; id: number; schema: PineSchema }
  | { kind: 'done'; id: number; scene: PineScene }
  | { kind: 'market'; id: number; timeframe: string }
  | { kind: 'error'; id: number; error: string }
