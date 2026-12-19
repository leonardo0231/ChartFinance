import { useState } from 'react'
import { useQuery } from '@tanstack/react-query'
import { api, message } from '../api'

const capabilities = {
  reasoning: 'Reasoning', vision: 'Vision', tools: 'Tool calling', search: 'Search',
  audioInput: 'Audio input', videoInput: 'Video input',
}
const availability = {
  responded: 'Responded recently', rate_limited: 'Rate-limited recently', unavailable: 'Unavailable recently',
  response_issue: 'Response issue recently', untested: 'No recent result',
}

type Model = {
  id: string; provider: string | null; capabilities: Array<keyof typeof capabilities>
  context_tokens: number | null; output_tokens: number | null; free_label: boolean
  availability: keyof typeof availability; rate_limited_recently: boolean
}

export const briefModelKey = ['market-brief-models']

export function BriefModels({ model, change, enabled = true, locked = false, expanded = false }: {
  model: string; change: (model: string) => void; enabled?: boolean; locked?: boolean; expanded?: boolean;
}) {
  const [search, setSearch] = useState('')
  const [provider, setProvider] = useState('')
  const [utility, setUtility] = useState('')
  const [status, setStatus] = useState('')
  const [limits, setLimits] = useState('')
  const [free, setFree] = useState(false)
  const catalog = useQuery({
    queryKey: briefModelKey,
    queryFn: ({ signal }) => api<{ models: string[]; details?: Model[] }>('/market-brief/models', 'GET', undefined, undefined, { signal }),
    enabled, staleTime: 30_000, refetchInterval: 60_000, retry: false,
  })
  const rows = catalog.data?.details ?? catalog.data?.models.map(id => ({
    id, provider: id.includes('/') ? id.split('/')[0] : null, capabilities: [], context_tokens: null,
    output_tokens: null, free_label: /(:free|-free|\/free)$/i.test(id), availability: 'untested' as const, rate_limited_recently: false,
  })) ?? []
  const providers = [...new Set(rows.map(row => row.provider).filter((item): item is string => Boolean(item)))].sort()
  const filtered = rows.filter(row =>
    (!search.trim() || row.id.toLowerCase().includes(search.trim().toLowerCase())) &&
    (!provider || row.provider === provider) &&
    (!utility || row.capabilities.some(item => item === utility)) &&
    (!status || row.availability === status) &&
    (!free || row.free_label) &&
    (!limits || (limits === 'rate' && row.rate_limited_recently) ||
      (limits === 'no-rate' && !row.rate_limited_recently) ||
      (limits === 'tokens' && Boolean(row.context_tokens || row.output_tokens)) ||
      (limits === 'unknown' && !row.context_tokens && !row.output_tokens)))
  const selected = rows.find(row => row.id === model)
  const groups = [...new Set(filtered.map(row => row.provider ?? 'Other'))]

  return <div className="brief-model-picker">
    <label>Model
      <select value={model} disabled={locked} onChange={event => change(event.target.value)}>
        <option value="">Auto (primary and fallback)</option>
        {model && !filtered.some(row => row.id === model) &&
          <option value={model}>{model}{selected ? ' (selected)' : ' (not in catalog)'}</option>}
        {groups.map(group => <optgroup key={group} label={group}>
          {filtered.filter(row => (row.provider ?? 'Other') === group).map(row =>
            <option key={row.id} value={row.id}>{row.id}</option>)}
        </optgroup>)}
      </select>
    </label>
    {catalog.isLoading && <p role="status" className="muted">Loading gateway models…</p>}
    {catalog.isError && <div className="brief-model-refresh muted" role="status">
      <span>{message(catalog.error)}</span>
      <button type="button" disabled={catalog.isFetching} onClick={() => void catalog.refetch()}>Reload models</button>
    </div>}
    {catalog.data && <details open={expanded || undefined}>
      <summary>Filter models <span>{filtered.length} of {rows.length}</span></summary>
      <div className="brief-model-filters">
        <label className="brief-model-search">Search model IDs
          <input type="search" value={search} onChange={event => setSearch(event.target.value)}/>
        </label>
        <label>Provider<select value={provider} onChange={event => setProvider(event.target.value)}>
          <option value="">All providers</option>
          {providers.map(id => <option key={id}>{id}</option>)}
        </select></label>
        <label>Utility<select value={utility} onChange={event => setUtility(event.target.value)}>
          <option value="">All utilities</option>
          {Object.entries(capabilities).map(([id, label]) => <option key={id} value={id}>{label}</option>)}
        </select></label>
        <label>Availability<select value={status} onChange={event => setStatus(event.target.value)}>
          <option value="">All availability</option>
          {Object.entries(availability).map(([id, label]) => <option key={id} value={id}>{label}</option>)}
        </select></label>
        <label>Limits<select value={limits} onChange={event => setLimits(event.target.value)}>
          <option value="">All limits</option>
          <option value="rate">Rate limit observed</option>
          <option value="no-rate">No recent rate limit observed</option>
          <option value="tokens">Token limits published</option>
          <option value="unknown">Token limits unknown</option>
        </select></label>
        <label className="brief-model-free"><input type="checkbox" checked={free} onChange={event => setFree(event.target.checked)}/> Free-labelled routes</label>
      </div>
      {!filtered.length && <p className="muted" role="status">No gateway models match these filters.</p>}
      <p className="muted">Availability reflects attempts in the last 15 minutes. The gateway does not publish usage quotas. A free label does not indicate unlimited access.</p>
    </details>}
    {selected && <p className="brief-model-meta muted">
      {availability[selected.availability]} · {selected.context_tokens?.toLocaleString() ?? 'Unknown'} context tokens
      {' · '}{selected.output_tokens?.toLocaleString() ?? 'Unknown'} output tokens
      {selected.free_label && ' · Free label'}
      {selected.rate_limited_recently && selected.availability !== 'rate_limited' && ' · Rate limit observed'}
      {selected.capabilities.length > 0 && ' · ' + selected.capabilities.map(item => capabilities[item]).join(', ')}
    </p>}
  </div>
}
