import { useEffect, useRef, useState } from 'react'
import { useQuery, useQueryClient } from '@tanstack/react-query'
import type { editor as MonacoEditor } from 'monaco-editor/esm/vs/editor/editor.api'
import { Check, Code2, Download, GitCommitHorizontal, Plus, Play } from 'lucide-react'
import { api, message } from '../api'
import { shareMobile } from '../mobile'
import { monaco } from './monaco-runtime'
import type { Attachment, ChartSettings, Diagnostic, DraftPreview, IndicatorResearch, Overlay, Revision, Script, ScriptManifest } from '../types'

type Props = { chart: ChartSettings; chartCount: number; snapshotId?: string; cutoff?: number; preview: (overlay: Overlay | undefined, draft?: DraftPreview) => void;
  attach: (attachment: Attachment, all: boolean) => void }

function parameters(value: string): Record<string, unknown> {
  const parsed: unknown = JSON.parse(value || '{}')
  if (typeof parsed !== 'object' || !parsed || Array.isArray(parsed)) throw new Error('Parameters must be a JSON object.')
  return parsed as Record<string, unknown>
}

export default function EditorPanel({ chart, chartCount, snapshotId, cutoff, preview, attach }: Props) {
  const client = useQueryClient()
  const list = useQuery({ queryKey: ['scripts'], queryFn: () => api<Script[]>('/scripts') })
  const [selection, setSelection] = useState('')
  const id = selection || list.data?.[0]?.id || ''
  const script = useQuery({ queryKey: ['script', id], queryFn: () => api<Script>('/scripts/' + id), enabled: !!id })
  const [revisionId, setRevisionId] = useState('')
  const revision = revisionId || script.data?.latest_revision || ''
  const [raw, setRaw] = useState('{}')
  const [draftManifest, setDraftManifest] = useState<ScriptManifest>()
  const [research, setResearch] = useState<{ key: string; report: IndicatorResearch; hash: string }>()
  const [diagnostics, setDiagnostics] = useState<Diagnostic[]>([])
  const [notice, setNotice] = useState('')
  const [error, setError] = useState('')
  const [pending, setPending] = useState(false)
  const [dirty, setDirty] = useState(false)
  const [newScript, setNewScript] = useState(false)
  const [title, setTitle] = useState('')
  const [kind, setKind] = useState('indicator')
  const mount = useRef<HTMLDivElement>(null)
  const editor = useRef<MonacoEditor.IStandaloneCodeEditor | null>(null)
  const touchEditor = useRef<HTMLTextAreaElement>(null)
  const draftSource = useRef('')
  const replacing = useRef(false)
  const researchKey = JSON.stringify([id, chart.symbol, chart.timeframe, snapshotId, cutoff])
  const latest = research?.key === researchKey ? research : undefined
  const lastContext = latest?.report.records.findLast(item => item.event === 'context')?.fields
  const markov = latest?.report.records.findLast(item => item.event === 'markov')?.fields
  const performance = latest?.report.records.findLast(item => item.event === 'exit')?.fields

  useEffect(() => {
    if (import.meta.env.MODE === 'mobile' || !mount.current) return
    const instance = monaco.editor.create(mount.current, { value: draftSource.current, language: 'python', theme: 'vs-dark',
      automaticLayout: true, minimap: { enabled: false }, fontSize: 13, lineHeight: 21, tabSize: 4,
      renderLineHighlight: 'line', padding: { top: 12 }, scrollBeyondLastLine: false,
      accessibilitySupport: 'auto', ariaLabel: 'Python source' })
    editor.current = instance
    const changes = instance.onDidChangeModelContent(() => {
      if (!replacing.current) editSource(instance.getValue())
    })
    return () => { changes.dispose(); instance.getModel()?.dispose(); instance.dispose(); editor.current = null }
  }, [])

  function editSource(source: string) {
    draftSource.current = source
    setDirty(true)
    setDraftManifest(undefined)
  }

  function showSource(source: string) {
    draftSource.current = source
    replacing.current = true
    editor.current?.setValue(source)
    if (touchEditor.current) touchEditor.current.value = source
    replacing.current = false
    setDirty(false)
    setDraftManifest(undefined)
    setResearch(undefined)
    setDiagnostics([])
    preview(undefined)
  }

  const loaded = useRef('')
  useEffect(() => {
    if (!script.data || loaded.current === script.data.id) return
    loaded.current = script.data.id
    showSource(script.data.source)
    setRaw('{}')
  }, [script.data])

  useEffect(() => {
    const model = editor.current?.getModel()
    if (model) monaco.editor.setModelMarkers(model, 'sdk', diagnostics.map(d => ({
      startLineNumber: d.line, endLineNumber: d.line, startColumn: d.column, endColumn: d.column + 1,
      message: d.message, severity: d.severity === 'warning' ? monaco.MarkerSeverity.Warning : monaco.MarkerSeverity.Error,
    })))
  }, [diagnostics])

  function select(id: string) {
    if (dirty && !window.confirm('Discard unsaved changes to this draft?')) return
    setSelection(id)
    setRevisionId('')
    setNotice('')
    setError('')
  }

  async function action(name: 'draft' | 'validate' | 'preview' | 'revision') {
    const source = draftSource.current
    if (!id || loaded.current !== id || (!editor.current && !touchEditor.current)) return
    setPending(true)
    setError('')
    setNotice('')
    try {
      if (name === 'draft') {
        await api('/scripts/' + id + '/draft', 'PUT', { source })
        setDirty(false)
        setNotice('Draft saved')
      } else if (name === 'validate') {
        const result = await api<{ diagnostics: Diagnostic[]; manifest?: ScriptManifest }>('/scripts/' + id + '/validate', 'POST', { source })
        setDiagnostics(result.diagnostics)
        setDraftManifest(result.manifest)
        setNotice(result.diagnostics.length ? '' : 'Validation passed')
      } else if (name === 'preview') {
        setResearch(undefined)
        const draft = { source, script_id: id, parameters: parameters(raw) }
        const result = await api<Overlay & { diagnostics: Diagnostic[]; manifest?: ScriptManifest;
          research?: IndicatorResearch; source_hash: string }>('/previews', 'POST',
          { ...draft, symbol: chart.symbol, timeframe: chart.timeframe, snapshot_id: snapshotId,
            cutoff, limit: snapshotId ? 20_000 : 600 })
        setDiagnostics(result.diagnostics)
        setDraftManifest(result.manifest)
        if (result.diagnostics.some(item => item.severity === 'error')) preview(undefined)
        else {
          preview(result, draft)
          if (result.research) setResearch({ key: researchKey, report: result.research, hash: result.source_hash })
          setNotice(result.provisional ? 'Draft preview · provisional' : 'Draft preview on ' + chart.symbol)
        }
      } else {
        const saved = await api<Revision>('/scripts/' + id + '/revisions', 'POST', { source })
        await api('/scripts/' + id + '/draft', 'PUT', { source })
        setRevisionId(saved.id)
        setDraftManifest(saved.manifest)
        setDirty(false)
        setNotice('Revision ' + saved.number + ' saved')
      }
      await Promise.all([client.invalidateQueries({ queryKey: ['script', id] }), client.invalidateQueries({ queryKey: ['scripts'] })])
    } catch (e) {
      setError(message(e))
    } finally {
      setPending(false)
    }
  }

  async function create(event: React.FormEvent) {
    event.preventDefault()
    setPending(true)
    try {
      const created = await api<Script>('/scripts', 'POST', { title, kind })
      setSelection(created.id)
      setRevisionId('')
      setNewScript(false)
      setTitle('')
      await client.invalidateQueries({ queryKey: ['scripts'] })
    } catch (err) { setError(message(err)) }
    finally { setPending(false) }
  }

  function attachRevision(all: boolean) {
    try {
      attach({ id: crypto.randomUUID(), revision_id: revision, title: script.data?.title, parameters: parameters(raw) }, all)
      preview(undefined)
      setNotice(all ? 'Revision attached to all visible charts' : 'Revision attached to ' + chart.symbol)
      setError('')
    } catch (err) { setError(message(err)) }
  }

  const savedManifest = script.data?.revisions?.find(item => item.id === revision)?.manifest
  const settings = Object.entries((draftManifest ?? (dirty ? undefined : savedManifest))?.parameters ?? {})
    .filter(([, spec]) => spec.title && ['integer', 'number', 'boolean', 'choice'].includes(spec.type))
  let values: Record<string, unknown> | undefined
  try { values = parameters(raw) } catch { /* The JSON field remains available for correction. */ }
  function changeParameter(name: string, value: number | boolean | string | undefined) {
    const next = { ...values }
    if (value === undefined) delete next[name]
    else next[name] = value
    setRaw(JSON.stringify(next, null, 2))
  }
  function downloadResearch() {
    if (!latest) return
    const report = { source_hash: latest.hash, ...latest.report }
    const data = JSON.stringify(report, null, 2)
    const mime = 'application/json'
    const name = `${id}-${chart.symbol}-research.json`
    if (import.meta.env.MODE === 'mobile') {
      const shareName = name.slice(0, -5).replace(/[^a-z0-9_.-]/gi, '_').slice(0, 127) + '.json'
      try { if (shareMobile(shareName, mime, data)) return }
      catch (error) { setError(message(error)); return }
    }
    const url = URL.createObjectURL(new Blob([data], { type: mime }))
    const link = document.createElement('a')
    link.href = url
    link.download = name
    link.click()
    setTimeout(() => URL.revokeObjectURL(url), 0)
  }

  function indent() {
    const input = touchEditor.current
    if (!input) return
    input.setRangeText('    ', input.selectionStart, input.selectionEnd, 'end')
    editSource(input.value)
    input.focus()
  }

  function focusDiagnostic(diagnostic: Diagnostic) {
    const input = touchEditor.current
    if (input) {
      const lines = input.value.split('\n')
      const index = lines.slice(0, Math.max(0, diagnostic.line - 1)).join('\n').length
        + (diagnostic.line > 1 ? 1 : 0) + Math.max(0, diagnostic.column - 1)
      input.focus()
      input.setSelectionRange(index, index + 1)
      return
    }
    editor.current?.setPosition({ lineNumber: diagnostic.line, column: diagnostic.column })
    editor.current?.focus()
  }

  return <div className="editor-panel">
    <div className="feature-toolbar">
      <Code2 size={16}/>
      <select aria-label="Script" value={id} onChange={event => select(event.target.value)}>{list.data?.map(item =>
        <option key={item.id} value={item.id}>{item.title}</option>)}</select>
      <button className="button" onClick={() => setNewScript(!newScript)}><Plus size={14}/> New script</button>
      <span className="muted dirty-label">{dirty ? 'Unsaved draft' : script.data?.kind ?? 'Python'}</span>
      <div className="toolbar-spacer"/>
      <button className="button" disabled={pending || !id} onClick={() => action('draft')}>Save draft</button>
      <button className="button" disabled={pending || !id} onClick={() => action('validate')}><Check size={14}/> Validate</button>
      <button className="button" disabled={pending || !id} onClick={() => action('revision')}><GitCommitHorizontal size={14}/> Save revision</button>
      <button className="button primary" disabled={pending || !id} onClick={() => action('preview')}><Play size={14}/> Preview</button>
    </div>
    {newScript && <form className="feature-toolbar" onSubmit={create}>
      <input aria-label="Script title" required maxLength={80} value={title} onChange={event => setTitle(event.target.value)} placeholder="Script name"/>
      <select aria-label="Script kind" value={kind} onChange={event => setKind(event.target.value)}><option value="indicator">Indicator</option><option value="strategy">Strategy</option></select>
      <button className="button primary" disabled={pending}>Create</button>
    </form>}
    <div className="editor-grid">{import.meta.env.MODE === 'mobile' ? <div className="touch-editor">
      <div className="touch-editor-heading"><label htmlFor="python-source">Python source</label>
        <button type="button" className="button" onClick={indent}>Indent</button></div>
      <textarea id="python-source" ref={touchEditor} autoCapitalize="off" autoComplete="off" autoCorrect="off"
        spellCheck={false} wrap="off" onChange={event => editSource(event.currentTarget.value)}/>
    </div> : <div className="monaco-host" ref={mount}/>}
      <div className="editor-settings">
        {values && settings.map(([name, spec]) => <label key={name}>
          {spec.title}
          {spec.type === 'boolean'
            ? <input type="checkbox" checked={(values[name] ?? spec.default) === true}
                onChange={event => changeParameter(name, event.target.checked)}/>
            : spec.type === 'choice' ? <select value={String(values[name] ?? spec.default)}
                onChange={event => changeParameter(name, event.target.value)}>
                {spec.choices?.map(choice => <option key={choice} value={choice}>{choice.replaceAll('_', ' ')}</option>)}
              </select>
            : <input type="number" defaultValue={String(values[name] ?? spec.default)}
                key={String(values[name] ?? spec.default)} min={spec.min ?? undefined} max={spec.max ?? undefined}
                step={spec.type === 'integer' ? 1 : 'any'}
                onBlur={event => changeParameter(name, Number.isFinite(event.target.valueAsNumber) ? event.target.valueAsNumber : undefined)}/>}
        </label>)}
        <label>Parameters (JSON)<textarea value={raw} onChange={event => setRaw(event.target.value)} spellCheck={false}/></label>
        <label>Saved revision<select value={revision} onChange={event => setRevisionId(event.target.value)}>
          {!script.data?.revisions?.length && <option value="">No revision saved</option>}
          {script.data?.revisions?.map(r => <option key={r.id} value={r.id}>Revision {r.number} · {r.sha256.slice(0, 7)}</option>)}
        </select></label>
        <button className="button" disabled={!revision} onClick={() => {
          const old = script.data?.revisions?.find(item => item.id === revision)
          if (old && (!dirty || window.confirm('Replace the draft with this revision?'))) {
            showSource(old.source)
            setDirty(true)
          }
        }}>Load revision into draft</button>
        <button className="button primary" disabled={!revision || script.data?.kind !== 'indicator'} onClick={() => attachRevision(false)}>Attach to {chart.symbol}</button>
        {chartCount > 1 && <button className="button" disabled={!revision || script.data?.kind !== 'indicator'} onClick={() => attachRevision(true)}>Attach to all charts</button>}
      </div></div>
    {latest && <div className="feature-toolbar" aria-label="Research preview">
      {lastContext && <span>H1 {lastContext.h1_trend} · M15 {String(lastContext.channel).replaceAll('_', ' ')}</span>}
      {markov && typeof markov.forecasts_scored === 'number' && <span>{markov.forecasts_scored} forecasts scored</span>}
      {performance && <span>{performance.closed_trades} simulated trades closed</span>}
      <div className="toolbar-spacer"/>
      <button className="button" onClick={downloadResearch}><Download size={14}/> Download research JSON</button>
    </div>}
    {(error || notice || diagnostics.length > 0) && <div className={'panel-notice ' + (error ? 'negative' : '')} role="status">
      {error || notice}{diagnostics.map((d, index) => <button className="diagnostic" key={index}
        onClick={() => focusDiagnostic(d)}>{d.line}:{d.column} · {d.message}</button>)}</div>}
  </div>
}

