import { useEffect, useRef, useState } from 'react'
import { useQuery } from '@tanstack/react-query'
import { Check, Plus, X } from 'lucide-react'
import { api, message } from '../api'
import type { Attachment, ChartSettings, Script } from '../types'
import { pineScripts } from './pine/PineTypes'

export function IndicatorPicker({ chart, close, attach }: {
  chart: ChartSettings; close: () => void; attach: (attachment: Attachment) => void
}) {
  const dialog = useRef<HTMLDialogElement>(null)
  const [search, setSearch] = useState('')
  const scripts = useQuery({ queryKey: ['scripts'], queryFn: () => api<Script[]>('/scripts') })
  const matches = (title: string) => title.toLowerCase().includes(search.trim().toLowerCase())
  const indicators = scripts.data?.filter(script => script.kind === 'indicator' && matches(script.title)) ?? []
  const pine = pineScripts.filter(script => matches(script.title))
  useEffect(() => { dialog.current?.showModal() }, [])
  return <dialog ref={dialog} className="status-modal indicator-picker" aria-labelledby="indicator-picker-title"
    onCancel={event => { event.preventDefault(); close() }}
    onClick={event => { if (event.target === event.currentTarget) close() }}>
    <div className="section-heading"><h2 id="indicator-picker-title">Indicators</h2>
      <button className="icon-button" aria-label="Close indicators" onClick={close}><X size={17}/></button>
    </div>
    <div className="indicator-list">
      <input type="search" aria-label="Search indicators" placeholder="Search indicators" value={search}
        onChange={event => setSearch(event.target.value)}/>
      <p className="muted">{chart.symbol} · {chart.timeframe}</p>
      {scripts.isError && <p role="alert">{message(scripts.error)}</p>}
      {scripts.isPending && <p role="status">Loading indicators…</p>}
      {!pine.length && !indicators.length && scripts.isSuccess ? <p>No matching indicators.</p> :
        <ul>{indicators.map(script => {
          const attached = chart.attachments.some(item => 'revision_id' in item && item.revision_id === script.latest_revision)
          return <li key={script.id}><span>{script.title}</span>
            <button className="button" disabled={!script.latest_revision || attached}
              aria-label={attached ? script.title + ' attached' : script.latest_revision ? 'Add ' + script.title : script.title + ' needs a saved revision'}
              onClick={() => {
                if (script.latest_revision) attach({ id: crypto.randomUUID(), revision_id: script.latest_revision, title: script.title })
              }}>{attached ? <><Check size={14}/> Added</> : script.latest_revision ? <><Plus size={14}/> Add</> : 'Draft'}</button>
          </li>
        })}{pine.map(script => {
          const attached = chart.attachments.some(item => 'pine_id' in item && item.pine_id === script.id)
          return <li key={script.id}><span>{script.title}</span>
            <button className="button" disabled={attached} aria-label={attached ? script.title + ' attached' : 'Add ' + script.title}
              onClick={() => attach({ id: crypto.randomUUID(), pine_id: script.id, title: script.title })}>
              {attached ? <><Check size={14}/> Added</> : <><Plus size={14}/> Add</>}
            </button>
          </li>
        })}</ul>}
    </div>
  </dialog>
}
