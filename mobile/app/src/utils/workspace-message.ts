const exportName = /^[A-Za-z0-9][A-Za-z0-9_.-]{0,126}\.(csv|json)$/i;
const modes = ['Research', 'Paper', 'Demo', 'Live'] as const;
const accounts = ['Demo', 'Live', 'Contest'] as const;
const exportLimit = 8 * 1024 * 1024;

export type WorkspaceStatus = {
  type: 'status'; source: 'fixture' | 'mt5'; mode: (typeof modes)[number];
  connected: boolean; armed: boolean; accountType?: (typeof accounts)[number];
};

type WorkspaceMessage = WorkspaceStatus | { type: 'ready' | 'pairing-required' | 'connection-lost' }
  | { type: 'route'; path: string } | { type: 'dialog'; open: boolean }
  | { type: 'export'; name: string; mime: 'text/csv' | 'application/json'; data: string };

function withinExportLimit(data: string) {
  if (data.length > exportLimit) return false;
  if (data.length <= exportLimit / 3) return true;
  let bytes = 0;
  for (const character of data) {
    const code = character.codePointAt(0)!;
    bytes += code < 0x80 ? 1 : code < 0x800 ? 2 : code < 0x10000 ? 3 : 4;
    if (bytes > exportLimit) return false;
  }
  return true;
}

export function parseMessage(text: string): WorkspaceMessage | undefined {
  if (text.length > exportLimit * 2 + 1024) return;
  let value;
  try {
    value = JSON.parse(text);
  } catch {
    return;
  }
  if (!value || typeof value !== 'object') return;
  if (value.type === 'ready' || value.type === 'pairing-required' || value.type === 'connection-lost') {
    return { type: value.type };
  }
  if (value.type === 'dialog' && typeof value.open === 'boolean') return { type: 'dialog', open: value.open };
  if (value.type === 'route' && typeof value.path === 'string' && /^\/[a-z-]*$/.test(value.path)) {
    return { type: 'route', path: value.path };
  }
  if (value.type === 'status' && (value.source === 'fixture' || value.source === 'mt5')
    && modes.includes(value.mode) && typeof value.connected === 'boolean' && typeof value.armed === 'boolean') {
    return { type: 'status', source: value.source, mode: value.mode, connected: value.connected, armed: value.armed,
      accountType: accounts.includes(value.accountType) ? value.accountType : undefined };
  }
  if (value.type === 'export' && typeof value.name === 'string' && exportName.test(value.name)
    && (value.mime === 'text/csv' || value.mime === 'application/json') && typeof value.data === 'string'
    && (value.mime === 'text/csv' ? /\.csv$/i : /\.json$/i).test(value.name)
    && withinExportLimit(value.data)) {
    return { type: 'export', name: value.name, mime: value.mime, data: value.data };
  }
}
