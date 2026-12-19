import * as SecureStore from 'expo-secure-store';
import { createContext, use, useCallback, useEffect, useMemo, useState, type PropsWithChildren } from 'react';
import { parseOrigin, workspaceUri } from '@/utils/host';

const originKey = 'chartfinance.host-origin.v1';

type Connection = { origin: string; uri: string };
type ConnectionState = {
  hydrated: boolean;
  savedOrigin: string;
  draftOrigin: string;
  connection: Connection | null;
  notice: string;
  connect: (origin: string, ticket?: string) => void;
  remember: (origin: string) => void;
  leave: (notice?: string) => void;
};

const ConnectionContext = createContext<ConnectionState | null>(null);

export function ConnectionProvider({ children }: PropsWithChildren) {
  const [hydrated, setHydrated] = useState(false);
  const [savedOrigin, setSavedOrigin] = useState('');
  const [draftOrigin, setDraftOrigin] = useState('');
  const [connection, setConnection] = useState<Connection | null>(null);
  const [notice, setNotice] = useState('');

  useEffect(() => {
    let active = true;
    void SecureStore.getItemAsync(originKey).then((value) => {
      if (value && active) setSavedOrigin(parseOrigin(value));
    }).catch(() => undefined).finally(() => {
      if (active) setHydrated(true);
    });
    return () => { active = false; };
  }, []);

  const connect = useCallback((origin: string, ticket?: string) => {
    setNotice('');
    setDraftOrigin(origin);
    setConnection({ origin, uri: workspaceUri(origin, ticket) });
  }, []);

  const remember = useCallback((origin: string) => {
    setSavedOrigin(origin);
    void SecureStore.setItemAsync(originKey, origin).catch(() => undefined);
  }, []);

  const leave = useCallback((message = '') => {
    setConnection(null);
    setNotice(message);
  }, []);

  const state = useMemo(() => ({ hydrated, savedOrigin, draftOrigin, connection, notice, connect, remember, leave }),
    [hydrated, savedOrigin, draftOrigin, connection, notice, connect, remember, leave]);
  return <ConnectionContext value={state}>{children}</ConnectionContext>;
}

export function useConnection() {
  const context = use(ConnectionContext);
  if (!context) throw new Error('Connection provider is required.');
  return context;
}
