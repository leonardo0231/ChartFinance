import type { IChartApi, IPrimitivePaneView, ISeriesApi, ISeriesPrimitive, Logical, SeriesType, UTCTimestamp } from 'lightweight-charts'
import type { PineScene, PineTable } from './PineTypes'

type Paint = (ctx: CanvasRenderingContext2D, width: number, height: number) => void

const fontSize = (size: string) => ({ tiny: 10, small: 11, normal: 12, large: 14 }[size] ?? 11)
const pattern = (style: string) => style === 'style_dashed' ? [5, 4] : style === 'style_dotted' ? [2, 3] : []

function badge(ctx: CanvasRenderingContext2D, x: number, y: number, width: number, text: string,
  size: string, background: string, color: string, above: boolean, side = false) {
  const lines = text.split('\n')
  const font = fontSize(size)
  ctx.font = font + 'px sans-serif'
  const w = Math.max(...lines.map(line => ctx.measureText(line).width)) + 10
  const h = (font + 2) * lines.length + 6
  const left = Math.max(0, Math.min(side ? x + 5 : x - w / 2, width - w - 2))
  const top = side ? y - h / 2 : above ? y - h - 4 : y + 4
  if (background) {
    ctx.fillStyle = background
    ctx.fillRect(left, top, w, h)
  }
  ctx.fillStyle = color
  ctx.textAlign = 'center'
  ctx.textBaseline = 'top'
  lines.forEach((line, i) => ctx.fillText(line, left + w / 2, top + 3 + i * (font + 2)))
}

function drawTable(ctx: CanvasRenderingContext2D, table: PineTable, width: number, height: number, stack: number) {
  const cols = Array<number>(table.columns).fill(12)
  const heights = Array<number>(table.rows).fill(0)
  const cells = table.cells.flatMap((row, y) => row.flatMap((cell, x) => {
    if (!cell || cell._merged || (!cell.text && !cell.bgcolor)) return []
    const merge = table.merges?.find(item => item.startCol === x && item.startRow === y)
    const last = merge?.endCol ?? x
    const font = fontSize(cell.text_size)
    ctx.font = font + 'px sans-serif'
    const needed = (ctx.measureText(cell.text).width + 12) / (last - x + 1)
    for (let i = x; i <= last; i++) cols[i] = Math.max(cols[i], needed)
    heights[y] = Math.max(heights[y], font + 7)
    return [{ cell, x, y, last, font }]
  }))
  const offsets = (sizes: number[]) => sizes.reduce<number[]>((positions, size) => [...positions, positions.at(-1)! + size], [0])
  const xs = offsets(cols), ys = offsets(heights)
  const w = xs.at(-1)!, h = ys.at(-1)!
  if (width <= 8 || h === 0) return 0
  const scale = Math.min(1, (width - 8) / w)
  const left = table.position.endsWith('right') ? width - w * scale - 5 : 5
  const top = table.position.startsWith('bottom') ? height - (h + stack) * scale - 5 : 5 + stack * scale
  ctx.save()
  ctx.translate(left, top)
  ctx.scale(scale, scale)
  if (table.bgcolor) {
    ctx.fillStyle = table.bgcolor
    ctx.fillRect(0, 0, w, h)
  }
  for (const { cell, x, y, last, font } of cells) {
    const span = xs[last + 1] - xs[x]
    if (cell.bgcolor) {
      ctx.fillStyle = cell.bgcolor
      ctx.fillRect(xs[x], ys[y], span, heights[y])
    }
    if (table.border_width && table.border_color) {
      ctx.strokeStyle = table.border_color
      ctx.lineWidth = table.border_width
      ctx.strokeRect(xs[x], ys[y], span, heights[y])
    }
    ctx.fillStyle = cell.text_color || '#e3ebf2'
    ctx.font = font + 'px sans-serif'
    ctx.textAlign = 'center'
    ctx.textBaseline = 'middle'
    ctx.fillText(cell.text, xs[x] + span / 2, ys[y] + heights[y] / 2)
  }
  if (table.frame_width && table.frame_color) {
    ctx.lineWidth = table.frame_width
    ctx.strokeStyle = table.frame_color
    ctx.strokeRect(0, 0, w, h)
  }
  ctx.restore()
  return h + 6
}

export function pineGeometry(chart: IChartApi, series: ISeriesApi<SeriesType>, scenes: PineScene[]): ISeriesPrimitive {
  const timeScale = chart.timeScale()
  const view = (z: 'bottom' | 'top', paint: Paint): IPrimitivePaneView => ({
    zOrder: () => z,
    renderer: () => ({
      draw: target =>
        target.useMediaCoordinateSpace(({ context, mediaSize }) => {
          context.save()
          paint(context, mediaSize.width, mediaSize.height)
          context.restore()
        }),
    }),
  })

  const draw = (front: boolean): Paint => (ctx, width, height) => {
    const range = timeScale.getVisibleLogicalRange()
    if (!range) return
    const dashboardOffsets = new Map<string, number>()
    for (const scene of scenes) {
      const first = scene.bars[0]
      if (!first) continue
      const start = timeScale.timeToIndex(first.time as UTCTimestamp)
      if (start === null) continue
      const x = (index: number) => timeScale.logicalToCoordinate((start + index) as Logical)
      const y = (price: number) => Number.isFinite(price) ? series.priceToCoordinate(price) : null
      const visible = (at: number) => start + at >= range.from - 1 && start + at <= range.to + 1
      const intersects = (a: number, b: number) => start + b >= range.from && start + a <= range.to
      if (!front) {
        const firstX = x(0), nextX = x(1)
        const space = firstX === null || nextX === null ? 1 : nextX - firstX
        for (const background of scene.backgrounds) {
          if (!visible(background.at)) continue
          const px = x(background.at)
          if (px === null) continue
          ctx.fillStyle = background.color
          ctx.fillRect(px - space / 2, 0, space + .35, height)
        }
        for (const box of scene.boxes) {
          const right = box.extend === 'r' ? width : x(box.right)
          const left = x(box.left), top = y(box.top), bottom = y(box.bottom)
          if (right === null || left === null || top === null || bottom === null || right < 0 || left > width) continue
          if (box.bgcolor) {
            ctx.fillStyle = box.bgcolor
            ctx.fillRect(left, top, right - left, bottom - top)
          }
          if (box.border_width && box.border_color) {
            ctx.strokeStyle = box.border_color
            ctx.lineWidth = box.border_width
            ctx.setLineDash(pattern(box.border_style))
            ctx.strokeRect(left, top, right - left, bottom - top)
          }
        }
        continue
      }
      ctx.setLineDash([])
      for (const curve of scene.curves) {
        ctx.lineWidth = curve.width
        for (let i = 1; i < curve.points.length; i++) {
          const a = curve.points[i - 1], b = curve.points[i]
          if (!a.color || !b.color || a.price === null || b.price === null || !intersects(a.at, b.at)) continue
          const ax = x(a.at), bx = x(b.at), ay = y(a.price), by = y(b.price)
          if (ax === null || bx === null || ay === null || by === null) continue
          ctx.strokeStyle = a.color
          ctx.beginPath()
          ctx.moveTo(ax, ay)
          ctx.lineTo(bx, by)
          ctx.stroke()
        }
      }
      for (const line of scene.lines) {
        if (!intersects(line.x1, line.extend === 'r' ? Infinity : line.x2) || !line.color) continue
        const a = x(line.x1), b = line.extend === 'r' ? width : x(line.x2)
        const first = y(line.y1), last = y(line.y2)
        if (a === null || b === null || first === null || last === null) continue
        ctx.strokeStyle = line.color
        ctx.lineWidth = line.width
        ctx.setLineDash(pattern(line.style))
        ctx.beginPath()
        ctx.moveTo(a, first)
        ctx.lineTo(b, last)
        ctx.stroke()
      }
      ctx.setLineDash([])
      for (const shape of scene.shapes) {
        const bar = scene.bars[shape.at]
        if (!bar || !visible(shape.at)) continue
        const px = x(shape.at), py = y(shape.price ?? (shape.above ? bar.high : bar.low))
        if (px === null || py === null) continue
        const direction = shape.above ? -1 : 1
        const units = shape.size === 'tiny' ? 4 : 5
        if (shape.triangle) {
          const tip = py + direction * 4
          ctx.fillStyle = shape.color
          ctx.beginPath()
          ctx.moveTo(px, tip)
          ctx.lineTo(px - units, tip + direction * units * 1.8)
          ctx.lineTo(px + units, tip + direction * units * 1.8)
          ctx.fill()
        }
        if (shape.text) badge(ctx, px, py + direction * (shape.triangle ? 10 : 3), width,
          shape.text, shape.size, shape.color, shape.textColor ?? '#fff', shape.above)
      }
      for (const label of scene.labels) {
        const current = visible(scene.bars.length - 1)
        if (!visible(label.x) && !(current && label.x >= scene.bars.length)) continue
        const px = x(label.x), py = y(label.y)
        if (px === null || py === null || py < 0 || py > height) continue
        badge(ctx, px, py, width, label.text, label.size, label.color, label.textcolor,
          label.style === 'style_label_down', label.style === 'style_label_left')
      }
      for (const table of scene.tables) {
        const stack = dashboardOffsets.get(table.position) ?? 0
        const used = drawTable(ctx, table, width, height, stack)
        dashboardOffsets.set(table.position, stack + used)
      }
    }
  }
  const views = [view('bottom', draw(false)), view('top', draw(true))]
  return { paneViews: () => views }
}
