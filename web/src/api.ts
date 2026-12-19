import { postMobile } from './mobile'

const prefix = '/api/v1'
let csrf = ''

export class ApiError extends Error {
  constructor(message: string, public readonly status: number, public readonly details?: unknown,
    public readonly requestId?: string) {
    super(message)
  }
}

export async function api<T>(path: string, method = 'GET', data?: unknown, headers?: Record<string, string>,
  options?: Pick<RequestInit, 'signal' | 'keepalive'>) {
  const response = await fetch(prefix + path, {
    method,
    headers: { ...(data === undefined ? {} : { 'Content-Type': 'application/json' }),
      ...(method === 'GET' ? {} : { 'X-CSRF-Token': csrf }), ...headers },
    body: data === undefined ? undefined : JSON.stringify(data),
    ...options,
  })
  if (response.status === 204) return undefined as T
  if (import.meta.env.MODE === 'mobile' && response.status === 401) postMobile({ type: 'pairing-required' })
  const result = await response.json()
  if (!response.ok) throw new ApiError(result.message ?? 'The local service is unavailable.', response.status,
    result.details, result.correlation_id ?? response.headers.get('X-Correlation-ID') ?? undefined)
  return result as T
}

export async function connectSession() {
  const ticket = new URLSearchParams(location.hash.slice(1)).get('ticket')
  if (ticket) history.replaceState(null, '', location.pathname + location.search)
  const result = await api<{ csrf: string }>('/session', ticket ? 'POST' : 'GET', ticket ? { ticket } : undefined)
  csrf = result.csrf
}

export function message(error: unknown) {
  return error instanceof Error ? error.message : String(error)
}

export function endpoint(path: string, values: Record<string, string | number | undefined>) {
  const query = new URLSearchParams()
  for (const [key, value] of Object.entries(values)) if (value !== undefined && value !== '') query.set(key, String(value))
  return path + '?' + query
}
