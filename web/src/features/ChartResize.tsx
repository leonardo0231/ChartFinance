import { useRef, type PointerEvent, type RefObject } from 'react'
import { GripHorizontal, Minus, Plus } from 'lucide-react'

const minimum = 400
const maximum = 4096
const step = 64

export function clampChartHeight(height: number) {
  return Math.min(maximum, Math.max(minimum, Math.round(height)))
}

export function ChartResize({ grid, height, save }: { grid: RefObject<HTMLDivElement | null>;
  height?: number; save: (height: number) => void }) {
  const drag = useRef<{ y: number; rowHeight: number; rows: number; next: number } | null>(null)

  function currentSize(element: HTMLDivElement) {
    const style = getComputedStyle(element)
    const rows = style.gridTemplateRows.split(' ').length
    const rowHeight = (element.clientHeight - (rows - 1) * parseFloat(style.rowGap)) / rows
    return { rows, rowHeight }
  }

  function start(event: PointerEvent<HTMLSpanElement>) {
    if (event.button !== 0 || !event.isPrimary || !grid.current) return
    const size = currentSize(grid.current)
    drag.current = { y: event.clientY, ...size, next: clampChartHeight(size.rowHeight) }
    event.currentTarget.setPointerCapture(event.pointerId)
  }

  function move(event: PointerEvent<HTMLSpanElement>) {
    const size = drag.current
    if (!size || !event.currentTarget.hasPointerCapture(event.pointerId)) return
    size.next = clampChartHeight(size.rowHeight + (event.clientY - size.y) / size.rows)
    grid.current?.style.setProperty('--chart-row-height', `${size.next}px`)
  }

  function finish(event: PointerEvent<HTMLSpanElement>) {
    const size = drag.current
    if (!size || !event.currentTarget.hasPointerCapture(event.pointerId)) return
    cancel()
    if (size.next !== Math.round(size.rowHeight)) save(size.next)
  }

  function cancel() {
    drag.current = null
    grid.current?.style.removeProperty('--chart-row-height')
  }

  function stepHeight(delta: number) {
    if (grid.current) save(clampChartHeight(currentSize(grid.current).rowHeight + delta))
  }

  return <div className="chart-size-controls" role="group" aria-label="Chart height">
    <button className="icon-button" title="Decrease chart height" aria-label="Decrease chart height"
      disabled={height === minimum} onClick={() => stepHeight(-step)}><Minus size={15}/></button>
    <span className="chart-resize-grip" onPointerDown={start} onPointerMove={move} onPointerUp={finish}
      onLostPointerCapture={cancel}><GripHorizontal size={16} aria-hidden="true"/> Chart height</span>
    <button className="icon-button" title="Increase chart height" aria-label="Increase chart height"
      disabled={height === maximum} onClick={() => stepHeight(step)}><Plus size={15}/></button>
  </div>
}
