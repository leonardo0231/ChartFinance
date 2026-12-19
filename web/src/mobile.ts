type MobileMessage =
  | { type: 'ready' | 'pairing-required' | 'connection-lost' }
  | { type: 'dialog'; open: boolean }
  | { type: 'route'; path: string }
  | { type: 'status'; source: string; connected: boolean; mode: string; armed: boolean; accountType?: string }
  | { type: 'export'; name: string; mime: string; data: string }

function bridge() {
  return (window as Window & { ReactNativeWebView?: { postMessage: (message: string) => void } }).ReactNativeWebView
}

export function postMobile(message: MobileMessage) {
  const native = bridge()
  if (!native) return false
  native.postMessage(JSON.stringify(message))
  return true
}

const exportLimit = 8 * 1024 * 1024

export function shareMobile(name: string, mime: string, data: string) {
  if (!bridge()) return false
  if (new TextEncoder().encode(data).byteLength > exportLimit) throw new Error('This export exceeds the 8 MiB mobile sharing limit.')
  return postMobile({ type: 'export', name, mime, data })
}

export function hasMobileBridge() {
  return Boolean(bridge())
}

export function observeMobileDialogs() {
  if (!bridge()) return
  let open = false
  const observer = new MutationObserver(records => {
    const dialogChanged = records.some(record => record.type === 'attributes' ||
      Array.from(record.removedNodes).some(node => node instanceof Element &&
        (node.matches('dialog[open]') || node.querySelector('dialog[open]'))))
    if (!dialogChanged) return
    const next = Boolean(document.querySelector('dialog[open]'))
    if (next === open) return
    open = next
    postMobile({ type: 'dialog', open })
  })
  observer.observe(document.body, { subtree: true, childList: true, attributes: true, attributeFilter: ['open'] })
}

export async function downloadMobile(path: string, name: string, mime: string) {
  const response = await fetch(path, { signal: AbortSignal.timeout(30_000) })
  if (response.status === 401) postMobile({ type: 'pairing-required' })
  if (!response.ok || !response.body) throw new Error('Unable to read the export. Reopen the backtest and retry.')
  const reader = response.body.getReader()
  const decoder = new TextDecoder()
  const parts: string[] = []
  let size = 0
  try {
    while (true) {
      const { done, value } = await reader.read()
      if (done) break
      size += value.byteLength
      if (size > exportLimit) throw new Error('This export exceeds the 8 MiB mobile sharing limit.')
      parts.push(decoder.decode(value, { stream: true }))
    }
    parts.push(decoder.decode())
  } finally {
    await reader.cancel().catch(() => {})
    reader.releaseLock()
  }
  shareMobile(name, mime, parts.join(''))
}
