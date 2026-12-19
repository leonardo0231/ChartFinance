import { URL } from 'react-native-url-polyfill';

export const USB_ORIGIN = 'http://127.0.0.1:8767';
const ticketPattern = /^[A-Za-z0-9_-]{43}$/;
const allowedRoutes = new Set(['/', '/editor', '/backtests', '/analysis', '/orders', '/signals', '/replay']);

export function parseOrigin(value: string): string {
  const address = value.trim();
  if (!/^https?:\/\//i.test(address) || /[\s\\]/.test(address)) {
    throw new Error('Enter an HTTPS address or use the USB address.');
  }
  const url = new URL(address);
  const supportedScheme = url.protocol === 'https:' || (url.protocol === 'http:' && url.hostname === '127.0.0.1');
  if (!supportedScheme || url.username || url.password || url.pathname !== '/' || url.search || url.hash) {
    throw new Error('Enter the host origin only, such as https://your-host.example. USB uses 127.0.0.1.');
  }
  return url.origin;
}

export function parseTicket(value: string) {
  const ticket = value.trim();
  if (!ticketPattern.test(ticket)) throw new Error('Paste the 43-character pairing code from the Windows host.');
  return ticket;
}

export function workspaceUri(origin: string, ticket?: string) {
  return `${origin}/${ticket ? `#ticket=${encodeURIComponent(ticket)}` : ''}`;
}

export function isWorkspaceUrl(value: string, origin: string) {
  try {
    const url = new URL(value);
    return url.origin === origin && !url.username && !url.password && allowedRoutes.has(url.pathname);
  } catch {
    return false;
  }
}

export async function checkHost(origin: string, signal: AbortSignal) {
  const expected = `${origin}/mobile/health`;
  const response = await fetch(expected, { signal, credentials: 'omit', redirect: 'error' });
  if (!response.ok || (response.url && response.url !== expected)) {
    throw new Error('The mobile host could not reach ChartFinance. Check both Windows services.');
  }
  const body: unknown = await response.json();
  if (!body || typeof body !== 'object' || !('service' in body) || !('version' in body)
    || body.service !== 'chartfinance-mobile' || body.version !== 1) {
    throw new Error('This address did not identify itself as a ChartFinance mobile host.');
  }
}
