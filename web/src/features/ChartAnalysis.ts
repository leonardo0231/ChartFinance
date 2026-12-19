import { useEffect, useRef } from 'react'
import { useQuery } from '@tanstack/react-query'
import { api } from '../api'
import type { Bar, BarPage, ChartSettings, DraftPreview, Overlay } from '../types'

type ChartOverlay = Overlay & Required<Pick<Overlay, 'visuals' | 'markers' | 'diagnostics'>>

export function visibleSignalShapes(overlay: Overlay, cutoff: number) {
  if (!overlay.visuals?.length) return overlay.visuals
  // The built-in Price Action indicator emits paired entry and exit shapes in bar order.
  // Replay receives the full snapshot, so match only events visible at the playhead.
  const priceAction = new Set(overlay.plots.filter(plot => plot.visible === false &&
    /(^|:)long_signal$/.test(plot.id) && plot.title === 'Long signal price').map(plot => plot.id.slice(0, -'long_signal'.length)))
  if (!priceAction.size) return overlay.visuals
  const active = new Map<string, number>()
  const finished = new Set<number>()
  overlay.visuals.forEach((shape, index) => {
    if (shape.kind !== 'shape' || shape.time > cutoff) return
    const match = /^(.*?)(?:(sl|tp2|be)_)?(long|short)$/.exec(shape.id)
    if (!match || !priceAction.has(match[1])) return
    const [, prefix, outcome, direction] = match
    const key = prefix + direction
    if (!outcome) active.set(key, index)
    else {
      const entry = active.get(key)
      if (entry !== undefined) finished.add(entry)
      active.delete(key)
    }
  })
  return finished.size ? overlay.visuals.filter((_, index) => !finished.has(index)) : overlay.visuals
}

export function signalExit(signal: Overlay['signals'][number], bars: Bar[]) {
  const side = signal.side.toLowerCase()
  if ((side !== 'buy' && side !== 'sell') || signal.limit != null || (signal.sl == null && signal.tp == null)) return
  const buy = side === 'buy'
  for (const bar of bars) {
    if (!bar.is_closed || bar.time <= signal.time) continue
    if (signal.sl != null && (buy ? bar.low <= signal.sl : bar.high >= signal.sl)) {
      return { time: bar.time, price: signal.sl, label: 'SL' }
    }
    if (signal.tp != null && (buy ? bar.high >= signal.tp : bar.low <= signal.tp)) {
      return { time: bar.time, price: signal.tp, label: 'TP' }
    }
  }
}

export function useChartAnalysis(settings: ChartSettings, page: BarPage | undefined, snapshotId: string | undefined,
  live: boolean, draft: DraftPreview | undefined) {
  const { id, symbol, timeframe } = settings
  const attachments = settings.attachments.filter(item => 'revision_id' in item)
  const last = page?.bars.at(-1)
  const closedTime = live || snapshotId ? undefined : page?.bars.findLast(bar => bar.is_closed)?.time
  const version = live && last ? JSON.stringify([page?.stream_id, page?.watermark, last.time, last.revision, last.is_closed]) : ''
  const lastRequest = useRef({ version: '', key: '' })
  const queryKey = ['attached', symbol, timeframe, draft ?? attachments, snapshotId, page?.connection_key, closedTime, live ? id : null]
  const key = JSON.stringify(queryKey)
  const query = useQuery({
    queryKey,
    queryFn: async ({ signal }) => {
      lastRequest.current = { key, version }
      const overlays: Overlay[] = []
      for (const request of draft ? [draft] : attachments) {
        const selection = 'revision_id' in request
          ? { revision_id: request.revision_id, parameters: request.parameters } : request
        overlays.push(await api<Overlay>('/previews', 'POST', {
          ...selection, symbol, timeframe, snapshot_id: snapshotId, live,
          limit: snapshotId ? 20_000 : 600, include_records: false, show_warmup: !!snapshotId,
        }, undefined, { signal }))
      }
      return {
        plots: overlays.flatMap((overlay, index) => overlay.plots.map(plot => ({ ...plot, id: index + ':' + plot.id }))),
        visuals: overlays.flatMap((overlay, index) => (overlay.visuals ?? []).map(item => ({ ...item, id: index + ':' + item.id }))),
        signals: overlays.flatMap(overlay => overlay.signals), markers: overlays.flatMap(overlay => overlay.markers ?? []),
        diagnostics: overlays.flatMap(overlay => overlay.diagnostics ?? []),
        provisional: overlays.some(overlay => overlay.provisional),
      } satisfies ChartOverlay
    },
    enabled: (draft !== undefined || attachments.length > 0) && (!live || Boolean(last)),
    retry: live ? false : undefined,
    staleTime: Infinity,
  })
  const { isEnabled, fetchStatus, refetch } = query
  useEffect(() => {
    if (!live || !isEnabled || fetchStatus !== 'idle' ||
        (lastRequest.current.key === key && lastRequest.current.version === version)) return
    // A single calculation stays in flight. The next one uses the latest bar revision.
    void refetch({ cancelRefetch: false })
  }, [key, version, live, isEnabled, fetchStatus, refetch])
  return query
}
