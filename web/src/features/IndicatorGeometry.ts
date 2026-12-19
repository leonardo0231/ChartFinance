import type { IChartApi, ISeriesApi, ISeriesPrimitive, SeriesType, UTCTimestamp } from 'lightweight-charts'
import type { Bar, IndicatorVisual, Plot, ZoneStats } from '../types'

type ZoneVisual = Extract<IndicatorVisual, { kind: 'zone' }>
export type ScoredZone = ZoneVisual & { stats: ZoneStats }

export function currentScoredZones(visuals: IndicatorVisual[] | undefined, through: number | undefined): ScoredZone[] {
  if (through === undefined) return []
  const latest = new Map<string, ScoredZone>()
  for (const zone of visuals ?? []) {
    if (zone.kind === 'zone' && zone.stats && zone.time <= through &&
        zone.time >= (latest.get(zone.id)?.time ?? -Infinity))
      latest.set(zone.id, { ...zone, stats: zone.stats, end: through })
  }
  return [...latest.values()].filter(zone => zone.stats.active).sort((a, b) => b.top - a.top)
}

export const zoneName = (stats: ZoneStats) => stats.side === 'support' ? 'Support' : 'Resistance'
export const zoneTouches = (stats: ZoneStats) => stats.touches + (stats.touches === 1 ? ' touch' : ' touches')
export const zoneProbability = (value: number | null) => value === null ? '—' : Math.round(value * 100) + '%'

export function scoredZoneLabel(stats: ZoneStats) {
  const outcomes = stats.bounce === null ? 'Needs history'
    : `Bounce ${zoneProbability(stats.bounce)} · Break ${zoneProbability(stats.break)}`
  return `${zoneName(stats)} · ${outcomes} · ${zoneTouches(stats)}`
}

export function lineWithGaps(chart: IChartApi, series: ISeriesApi<SeriesType>,
  points: Plot['points'], color: string, width: number): ISeriesPrimitive {
  const timeScale = chart.timeScale()
  return {
    paneViews: () => [{
      renderer: () => ({ draw: target => target.useMediaCoordinateSpace(({ context: ctx, mediaSize }) => {
        const range = timeScale.getVisibleRange()
        if (!range) return
        let first = 0, end = points.length
        while (first < end) {
          const middle = (first + end) >>> 1
          if (points[middle].time < Number(range.from)) first = middle + 1
          else end = middle
        }
        ctx.save()
        ctx.strokeStyle = color
        ctx.lineWidth = width
        ctx.beginPath()
        let connected = false
        for (let i = Math.max(0, first - 1); i < points.length; i++) {
          const { time, value } = points[i]
          const x = timeScale.timeToCoordinate(time as UTCTimestamp)
          const y = value === null ? null : series.priceToCoordinate(value)
          if (x === null || y === null) {
            connected = false
          } else if (connected) {
            ctx.lineTo(x, y)
          } else {
            ctx.moveTo(x, y)
            connected = true
          }
          if (x !== null && x > mediaSize.width) break
        }
        ctx.stroke()
        ctx.restore()
      }) }),
    }],
  }
}

export function indicatorGeometry(chart: IChartApi, series: ISeriesApi<SeriesType>,
  visuals: IndicatorVisual[], bars: () => Bar[], scored: ScoredZone[]): ISeriesPrimitive {
  const zones = new Map<string, ZoneVisual>()
  for (const visual of visuals) {
    if (visual.kind === 'zone' && !visual.stats) zones.set(visual.id + ':' + visual.start, visual)
  }
  const foreground = visuals.filter(item => item.kind !== 'zone')
  const timeScale = chart.timeScale()
  const x = (time: number) => timeScale.timeToCoordinate(time as UTCTimestamp)
  const y = (price: number) => series.priceToCoordinate(price)
  const latestZones = Array.from(zones.values())
  let lastBars: Bar[] | undefined
  let byTime = new Map<number, Bar>()
  return {
    paneViews: () => [
      {
        zOrder: () => 'bottom',
        renderer: () => ({ draw: target => target.useMediaCoordinateSpace(({ context: ctx, mediaSize }) => {
          const range = timeScale.getVisibleRange()
          if (!range) return
          const lastTime = bars().at(-1)?.time
          ctx.save()
          const tags = new Map<string, { text: string; color: string; y: number }>()
          for (const zone of latestZones) {
            if (zone.end < Number(range.from) || zone.start > Number(range.to)) continue
            const a = x(zone.start), b = x(zone.end), top = y(zone.top), bottom = y(zone.bottom)
            if (a === null || b === null || top === null || bottom === null || b < 0 || a > mediaSize.width) continue
            ctx.fillStyle = ctx.strokeStyle = zone.color
            ctx.lineWidth = 1
            const left = Math.min(a, b), upper = Math.min(top, bottom)
            ctx.fillRect(left, upper, Math.abs(b - a), Math.abs(bottom - top))
            ctx.strokeRect(left, upper, Math.abs(b - a), Math.abs(bottom - top))
            if (zone.end === lastTime && zone.text) {
              tags.set(zone.id, { text: zone.text, color: zone.color.slice(0, 7), y: (top + bottom) / 2 })
            }
          }
          ctx.font = '10px sans-serif'
          ctx.textAlign = 'left'
          ctx.textBaseline = 'middle'
          for (const tag of tags.values()) {
            const width = ctx.measureText(tag.text).width + 8
            const left = mediaSize.width - width
            const top = Math.min(Math.max(0, tag.y - 8), mediaSize.height - 16)
            ctx.fillStyle = tag.color
            ctx.fillRect(left, top, width, 16)
            ctx.fillStyle = '#111820'
            ctx.fillText(tag.text, left + 4, top + 8)
          }
          ctx.restore()
        }) }),
      },
      {
        zOrder: () => 'top',
        renderer: () => ({ draw: target => target.useMediaCoordinateSpace(({ context: ctx, mediaSize }) => {
          const range = timeScale.getVisibleRange()
          if (!range) return
          const from = Number(range.from), to = Number(range.to)
          type Label = { x: number; y: number; text: string; color: string; offset: number; above: boolean }
          const labels = new Map<string, Label[]>()
          const addLabel = (id: string, label: Label) => {
            const group = labels.get(id)
            if (group) group.push(label)
            else labels.set(id, [label])
          }
          const currentBars = bars()
          if (lastBars !== currentBars) {
            byTime = new Map(currentBars.map(bar => [bar.time, bar]))
            lastBars = currentBars
          }
          ctx.save()
          const scoredTags: Array<{ zone: ScoredZone; anchor: number }> = []
          for (const zone of scored) {
            const start = Math.max(zone.start, currentBars[0]?.time ?? zone.start)
            if (zone.end < from || start > to || start > zone.end) continue
            const a = x(start), b = x(zone.end), upper = y(zone.top), lower = y(zone.bottom)
            if (a === null || b === null || upper === null || lower === null || b < 0 || a > mediaSize.width) continue
            const left = Math.max(0, a), right = Math.min(mediaSize.width, b)
            const height = Math.max(2, lower - upper), width = Math.max(2, right - left)
            ctx.fillStyle = zone.color
            ctx.strokeStyle = zone.color.slice(0, 7) + 'a0'
            ctx.lineWidth = 1
            ctx.setLineDash(zone.stats.side === 'resistance' ? [4, 3] : [])
            ctx.fillRect(left, upper, width, height)
            ctx.strokeRect(left, upper, width, height)
            const anchor = (upper + lower) / 2
            if (anchor >= 0 && anchor <= mediaSize.height && b <= mediaSize.width) scoredTags.push({ zone, anchor })
          }
          ctx.setLineDash([])
          for (const item of foreground) {
            if (item.kind === 'segment') {
              if (item.end < from || item.start > to) continue
              const a = x(item.start), b = x(item.end), top = y(item.first), end = y(item.last)
              if (a === null || b === null || top === null || end === null || b < 0 || a > mediaSize.width) continue
              ctx.strokeStyle = item.color
              ctx.lineWidth = item.width
              ctx.setLineDash([4, 3])
              ctx.beginPath()
              ctx.moveTo(a, top)
              ctx.lineTo(b, end)
              ctx.stroke()
              ctx.setLineDash([])
              addLabel(item.id, { x: b, y: end, text: item.text, color: item.color, offset: 0, above: true })
            } else if (item.kind === 'shape') {
              if (item.time < from || item.time > to) continue
              const bar = byTime.get(item.time), px = x(item.time)
              const above = item.location === 'abovebar'
              const anchor = bar ? y(above ? bar.high : bar.low) : null
              if (px === null || anchor === null || px < 0 || px > mediaSize.width) continue
              const size = item.size === 'tiny' ? 4 : 5
              const py = anchor + (above ? -1 : 1) * (size + 5)
              ctx.fillStyle = ctx.strokeStyle = item.color
              ctx.lineWidth = 1.5
              drawShape(ctx, item.style, px, py, size)
              addLabel(item.id, { x: px, y: py, text: item.text, color: item.color, offset: size, above })
            }
          }
          const placed: Array<{ left: number; top: number; width: number }> = []
          ctx.font = '10px sans-serif'
          ctx.textAlign = 'left'
          ctx.textBaseline = 'top'
          for (const label of Array.from(labels.values()).flatMap(group => group.slice(-8))) {
            if (!label.text || label.x < 0 || label.x > mediaSize.width || label.y < 0 || label.y > mediaSize.height) continue
            const width = ctx.measureText(label.text).width + 8
            const left = Math.max(2, Math.min(label.x - width / 2, mediaSize.width - width - 2))
            const top = [3, 11, 19].flatMap(gap => [label.above, !label.above].map(above =>
              label.y + (above ? -16 - gap - label.offset : gap + label.offset)
            )).find(top => top >= 2 && top + 18 <= mediaSize.height && !placed.some(other =>
              left < other.left + other.width + 3 && left + width + 3 > other.left &&
              top < other.top + 19 && top + 19 > other.top))
            if (top === undefined) continue
            placed.push({ left, top, width })
            ctx.fillStyle = label.color
            ctx.fillText(label.text, left + 4, top + 3)
          }
          ctx.font = '11px sans-serif'
          ctx.textBaseline = 'middle'
          for (const { zone, anchor } of scoredTags) {
            const full = scoredZoneLabel(zone.stats)
            const text = ctx.measureText(full).width + 13 <= mediaSize.width
              ? full : zoneName(zone.stats) + ' · ' + zoneTouches(zone.stats)
            const width = ctx.measureText(text).width + 12
            const left = mediaSize.width - width - 4
            const top = [0, -20, 20, -40, 40, -60, 60].map(offset =>
              Math.min(Math.max(2, anchor - 9 + offset), mediaSize.height - 20)
            ).find(top => top >= 2 && !placed.some(other =>
              left < other.left + other.width && top < other.top + 19 && top + 19 > other.top))
            if (top === undefined || left < 2) continue
            placed.push({ left, top, width })
            ctx.fillStyle = '#18232c'
            ctx.fillRect(left, top, width, 18)
            ctx.fillStyle = zone.color.slice(0, 7)
            ctx.fillRect(left, top, 2, 18)
            ctx.fillStyle = '#edf5fa'
            ctx.fillText(text, left + 7, top + 9)
          }
          ctx.restore()
        }) }),
      },
    ],
  }
}

function drawShape(ctx: CanvasRenderingContext2D, style: string, x: number, y: number, s: number) {
  ctx.beginPath()
  if (style === 'circle') {
    ctx.arc(x, y, s, 0, Math.PI * 2)
  } else if (style === 'xcross') {
    ctx.moveTo(x - s, y - s)
    ctx.lineTo(x + s, y + s)
    ctx.moveTo(x + s, y - s)
    ctx.lineTo(x - s, y + s)
    ctx.stroke()
    return
  } else if (style === 'diamond') {
    ctx.moveTo(x, y - s)
    ctx.lineTo(x + s, y)
    ctx.lineTo(x, y + s)
    ctx.lineTo(x - s, y)
  } else {
    const direction = style === 'triangleup' ? 1 : -1
    ctx.moveTo(x, y - s * direction)
    ctx.lineTo(x + s, y + s * direction)
    ctx.lineTo(x - s, y + s * direction)
  }
  ctx.closePath()
  ctx.fill()
}

