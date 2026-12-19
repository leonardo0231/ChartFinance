import type { Kline, PineBox, PineLabel, PineLine, PinePlot, PineScene, PineTable } from './PineTypes'

type Trade = {
  entry_id: string; entry_time: number; entry_price: number; size: number
  exit_id?: string; exit_time?: number; exit_price?: number
}

export function pineScene(plots: Record<string, PinePlot>,
  strategy: { opentrades: Trade[]; closedtrades: Trade[] } | undefined, bars: Kline[]): PineScene {
  const indexes = new Map(bars.map((bar, index) => [bar.openTime, index]))
  const drawings = <T extends { _deleted?: boolean }>(name: string) =>
    ((plots[name]?.data.at(-1)?.value ?? []) as T[]).filter(item => !item._deleted)
  const scene: PineScene = {
    bars: bars.map(({ openTime, high, low }) => ({ time: openTime / 1000, high, low })),
    backgrounds: [], curves: [], shapes: [],
    boxes: drawings<PineBox>('__boxes__'), lines: drawings<PineLine>('__lines__'),
    labels: drawings<PineLabel>('__labels__'), tables: drawings<PineTable>('__tables__'),
  }
  for (const [key, plot] of Object.entries(plots)) {
    if (key.startsWith('__') || plot.options.display === 'none') continue
    const options = plot.options
    const curve = { width: options.linewidth ?? 1, points: [] } as PineScene['curves'][number]
    for (const sample of plot.data) {
      const index = indexes.get(sample.time)
      if (index === undefined) continue
      const at = index + (sample.options?.offset ?? options.offset ?? 0)
      if (at < 0) continue
      const color = sample.options ? sample.options.color : options.color
      if (options.style === 'background') {
        if (sample.value && color) scene.backgrounds.push({ at, color })
      } else if (options.style === 'shape') {
        if (!sample.value) continue
        const styling = { ...options, ...sample.options }
        scene.shapes.push({
          at, color: color ?? '#2962ff', above: styling.location !== 'BelowBar',
          triangle: !styling.shape?.includes('label'), size: styling.size ?? 'tiny',
          text: styling.text, textColor: styling.textcolor,
        })
      } else {
        const price = typeof sample.value === 'number' && Number.isFinite(sample.value) ? sample.value : null
        curve.points.push({ at, price, color: color ?? undefined })
      }
    }
    if (curve.points.some(point => point.price !== null)) scene.curves.push(curve)
  }
  if (strategy) {
    const rendered = new Set<string>()
    const add = (time: number, price: number, label: string, above: boolean, color: string) => {
      const index = indexes.get(time)
      const key = JSON.stringify([index, price, label, above])
      if (index === undefined || rendered.has(key) || !Number.isFinite(price)) return
      rendered.add(key)
      scene.shapes.push({ at: index, price, above, color, triangle: true, size: 'small', text: label })
    }
    for (const trade of strategy.opentrades) {
      add(trade.entry_time, trade.entry_price, trade.entry_id, trade.size < 0, '#67a5fa')
    }
    for (const trade of strategy.closedtrades) {
      if (trade.exit_time !== undefined && trade.exit_price !== undefined)
        add(trade.exit_time, trade.exit_price, trade.exit_id || 'Exit', trade.size > 0, '#7651a5')
    }
  }
  return scene
}
