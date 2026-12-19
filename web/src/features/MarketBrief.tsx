import { useEffect, useId, useRef, useState } from 'react'
import { useQueryClient } from '@tanstack/react-query'
import { FileChartColumn, X } from 'lucide-react'
import { api, ApiError, message } from '../api'
import { intervalSeconds, type Attachment, type Bar } from '../types'
import { BriefModels, briefModelKey } from './BriefModels'
import { BriefSections, briefAttachments, utcTime, type ChartBriefReport, type ReportLanguage } from './brief-display'

type MarketBriefReport = ChartBriefReport & {
  requested_model: string | null
  returned_model: string | null
  duration_ms: number | null
}
type BriefAttachment = { revision_id: string; parameters?: Record<string, unknown> }
type ChartContext = { symbol: string; timeframe: string; connectionKey?: string; closedBar?: Bar }

export function MarketBrief({ attachments, ...context }: ChartContext & { attachments: Attachment[] }) {
  const selected = briefAttachments(attachments)
  const chartKey = JSON.stringify([context.symbol, context.timeframe, context.connectionKey, selected])
  return <MarketBriefDialog key={chartKey} {...context} attachments={selected}/>
}

function MarketBriefDialog({ symbol, timeframe, connectionKey, closedBar, attachments }:
  ChartContext & { attachments: BriefAttachment[] }) {
  const titleId = useId()
  const descriptionId = useId()
  const dialog = useRef<HTMLDialogElement>(null)
  const trigger = useRef<HTMLButtonElement>(null)
  const closeButton = useRef<HTMLButtonElement>(null)
  const request = useRef<AbortController | null>(null)
  const [language, setLanguage] = useState<ReportLanguage>('English')
  const [model, setModel] = useState('')
  const [reports, setReports] = useState<Partial<Record<string, MarketBriefReport>>>({})
  const [errors, setErrors] = useState<Partial<Record<string, { text: string; requestId?: string }>>>({})
  const [isOpen, setIsOpen] = useState(false)
  const [clock, setClock] = useState(Date.now)
  const [running, setRunning] = useState(false)
  const queries = useQueryClient()
  const reportKey = JSON.stringify([language, model])
  const report = reports[reportKey]
  const error = errors[reportKey]
  const canGenerate = Boolean(closedBar && connectionKey)
  const staleAt = report && Date.parse(report.as_of_utc) + intervalSeconds[timeframe] * 1000
  const stale = report && (Boolean(error) || (staleAt !== undefined && clock >= staleAt) ||
    report.latest_closed_bar_time !== closedBar?.time ||
    report.latest_closed_bar_revision !== closedBar?.revision)
  const anchorClose = closedBar && new Date((closedBar.time + intervalSeconds[timeframe]) * 1000).toISOString()

  useEffect(() => () => request.current?.abort(), [])
  useEffect(() => {
    if (!isOpen || staleAt === undefined || clock >= staleAt) return
    const timer = window.setTimeout(() => setClock(Date.now()), Math.max(0, staleAt - Date.now()))
    return () => window.clearTimeout(timer)
  }, [clock, isOpen, staleAt])

  function open() {
    dialog.current?.showModal()
    setClock(Date.now())
    setIsOpen(true)
    closeButton.current?.focus()
  }

  function close() {
    dialog.current?.close()
    setIsOpen(false)
    trigger.current?.focus()
  }

  async function generate() {
    if (!closedBar || !connectionKey || !canGenerate || request.current) return
    const controller = new AbortController()
    request.current = controller
    setRunning(true)
    try {
      const result = await api<MarketBriefReport>('/market-brief', 'POST', {
        symbol, timeframe, connection_key: connectionKey, bar_time: closedBar.time, bar_revision: closedBar.revision,
        report_language: language, ...(model ? { model } : {}), ...(attachments.length ? { attachments } : {}),
      }, undefined, { signal: controller.signal })
      if (!controller.signal.aborted) {
        setClock(Date.now())
        setReports(old => ({ ...old, [reportKey]: result }))
        setErrors(old => ({ ...old, [reportKey]: undefined }))
      }
    } catch (reason) {
      if (!controller.signal.aborted) setErrors(old => ({ ...old, [reportKey]: {
        text: message(reason), requestId: reason instanceof ApiError ? reason.requestId : undefined,
      } }))
    } finally {
      if (!controller.signal.aborted) void queries.invalidateQueries({ queryKey: briefModelKey })
      request.current = null
      if (!controller.signal.aborted) setRunning(false)
    }
  }

  return <>
    <button ref={trigger} type="button" className="icon-button market-brief-trigger" aria-label="Market Brief"
      aria-haspopup="dialog" title="Market Brief" onClick={open}>
      <FileChartColumn size={16} aria-hidden="true"/><span>Market Brief</span>
    </button>
    <dialog ref={dialog} className="status-modal market-brief-dialog" aria-labelledby={titleId} aria-describedby={descriptionId}
      onCancel={event => { event.preventDefault(); close() }} onKeyDown={event => event.stopPropagation()}>
      <header className="market-brief-heading">
        <div>
          <h2 id={titleId}>Market Brief</h2>
          <p><bdi>{symbol}</bdi> <span className="quote-frame">{timeframe}</span></p>
        </div>
        <button ref={closeButton} type="button" className="icon-button" aria-label="Close Market Brief" onClick={close}>
          <X size={18} aria-hidden="true"/>
        </button>
      </header>
      <div className="market-brief-body">
        <p id={descriptionId} className="muted">Uses completed source candles for every chart style, including Heikin-Ashi.
          Generating a brief sends the chart snapshot through the local gateway to its model provider.</p>
        <form className="market-brief-controls" onSubmit={event => { event.preventDefault(); void generate() }}>
          <BriefModels model={model} change={setModel} enabled={isOpen} locked={running}/>
          <label>Report language
            <select value={language} disabled={running} onChange={event => setLanguage(event.target.value as ReportLanguage)}>
              <option value="English">English</option><option value="Persian" lang="fa">فارسی</option>
            </select>
          </label>
          <button type="submit" className="button primary" disabled={!canGenerate} aria-disabled={running || undefined}>
            {running ? 'Generating…' : report ? 'Refresh brief' : 'Generate brief'}
          </button>
        </form>
        <p className="market-brief-anchor muted" role="status">
          {running ? 'Generating a brief from the selected chart snapshot…' :
            anchorClose ? <>Latest chart close · {utcTime(anchorClose)}</> : 'Waiting for a closed chart bar.'}
        </p>
        {!running && error && <div className="market-brief-error">
          <p role="alert">{error.text}</p>
          {error.requestId && <p className="market-brief-request muted">Request ID <code>{error.requestId}</code></p>}
        </div>}
        {!report && <div className="market-brief-empty" aria-busy={running}>
          <p>{error && !running ? 'Market Brief unavailable' : 'Market state, evidence and conditions to watch will appear here.'}</p>
        </div>}
        {report && <article className="market-brief-report" aria-label="Generated market analysis" aria-busy={running}>
          <div className="market-brief-provenance">
            <span>As of {utcTime(report.as_of_utc)} <span aria-hidden="true">·</span> {report.source === 'fixture' ? 'Synthetic feed' : 'MT5'}</span>
            {stale && <span className="pill tone-amber" role="status">Stale brief</span>}
          </div>
          <BriefSections report={report}/>
          <details className="market-brief-details">
            <summary>Model details</summary>
            <dl>
              <div><dt>Requested model</dt><dd>{report.requested_model}</dd></div>
              <div><dt>Returned model</dt><dd>{report.returned_model ?? 'Unavailable'}</dd></div>
              <div><dt>Request duration</dt><dd>{report.duration_ms === null ? 'Unavailable' : (report.duration_ms / 1000).toFixed(1) + ' s'}</dd></div>
            </dl>
          </details>
        </article>}
      </div>
    </dialog>
  </>
}
