import MaterialIcons from '@expo/vector-icons/MaterialIcons';
import { Directory, File, Paths } from 'expo-file-system';
import { Redirect, router } from 'expo-router';
import { Stack } from 'expo-router/stack';
import * as Sharing from 'expo-sharing';
import { useEffect, useMemo, useRef, useState } from 'react';
import { ActivityIndicator, Alert, BackHandler, Linking, Pressable, StyleSheet, Text, View } from 'react-native';
import { useSafeAreaInsets } from 'react-native-safe-area-context';
import { WebView, type WebViewMessageEvent } from 'react-native-webview';
import { useConnection } from '@/components/connection-provider';
import { colors, radius, sizing, spacing, type } from '@/theme';
import { isWorkspaceUrl, workspaceUri } from '@/utils/host';
import { parseMessage, type WorkspaceStatus } from '@/utils/workspace-message';

const dismissDialog = `(() => {
  const dialog = [...document.querySelectorAll('dialog[open]')].at(-1);
  if (dialog?.requestClose) dialog.requestClose();
  else if (dialog?.dispatchEvent(new Event('cancel', { cancelable: true }))) dialog.close();
  else if (!dialog) document.activeElement?.dispatchEvent(new KeyboardEvent('keydown', { key: 'Escape', bubbles: true }));
})(); true;`;

export function WorkspaceScreen() {
  const { connection } = useConnection();
  if (!connection) return <Redirect href="/" />;
  return <Workspace origin={connection.origin} uri={connection.uri} />;
}

function Workspace({ origin, uri }: { origin: string; uri: string }) {
  const { leave, remember } = useConnection();
  const insets = useSafeAreaInsets();
  const browser = useRef<WebView>(null);
  const hasHistory = useRef(false);
  const hasDialog = useRef(false);
  const path = useRef('/');
  const pendingShare = useRef(false);
  const sessionOpened = useRef(false);
  const returning = useRef(false);
  const [ready, setReady] = useState(false);
  const [failure, setFailure] = useState('');
  const [status, setStatus] = useState<WorkspaceStatus>();
  const [offline, setOffline] = useState(false);
  const [page, setPage] = useState({ uri, attempt: 0 });
  const source = useMemo(() => ({ uri: page.uri }), [page.uri]);

  useEffect(() => {
    if (ready || failure) return;
    const timeout = setTimeout(() => setFailure('The workspace took too long to respond. Check the Windows host.'), 20_000);
    return () => clearTimeout(timeout);
  }, [ready, failure]);

  useEffect(() => {
    const subscription = BackHandler.addEventListener('hardwareBackPress', () => {
      if (!browser.current) return false;
      if (hasDialog.current) {
        browser.current.injectJavaScript(dismissDialog);
        return true;
      }
      if (hasHistory.current) {
        browser.current.goBack();
        return true;
      }
      if (path.current !== '/') {
        browser.current.injectJavaScript('if (window.history.length > 1) window.history.back(); else window.location.replace("/"); true;');
        return true;
      }
      return false;
    });
    return () => subscription.remove();
  }, []);

  function showHost() {
    const change = () => { leave(); router.replace('/'); };
    if (status?.armed) {
      Alert.alert('Return to host settings?', 'Armed strategies continue on Windows. To stop them, use Disarm in the workspace.',
        [{ text: 'Stay here', style: 'cancel' }, { text: 'Host settings', onPress: change }]);
      return;
    }
    change();
  }

  async function shareExport(name: string, mimeType: string, data: string) {
    if (pendingShare.current) return;
    pendingShare.current = true;
    try {
      if (!await Sharing.isAvailableAsync()) throw new Error('Sharing is unavailable.');
      const exports = new Directory(Paths.cache, 'workspace-exports');
      exports.create({ idempotent: true });
      for (const entry of exports.list()) {
        // Give external apps time to read a file after the Android chooser closes.
        const written = Number(entry.name);
        if (Number.isFinite(written) && written > 0 && Date.now() - written > 86_400_000) entry.delete();
      }
      const directory = new Directory(exports, String(Date.now()));
      directory.create();
      const file = new File(directory, name);
      file.create();
      file.write(data);
      await Sharing.shareAsync(file.uri, { mimeType, dialogTitle: 'Share ChartFinance export' });
    } catch {
      Alert.alert('Could not share the export', 'Try exporting the file again.');
    } finally {
      pendingShare.current = false;
    }
  }

  function onMessage(event: WebViewMessageEvent) {
    if (returning.current || !isWorkspaceUrl(event.nativeEvent.url, origin)) return;
    const message = parseMessage(event.nativeEvent.data);
    if (!message) return;
    switch (message.type) {
      case 'ready':
        sessionOpened.current = true;
        remember(origin);
        setFailure('');
        setReady(true);
        break;
      case 'pairing-required':
        returning.current = true;
        leave('Pairing expired or the code was already used. Generate a fresh code on Windows.');
        router.replace('/');
        break;
      case 'route':
        path.current = message.path;
        break;
      case 'status':
        setOffline(false);
        setStatus(message);
        break;
      case 'connection-lost':
        setOffline(true);
        break;
      case 'dialog':
        hasDialog.current = message.open;
        break;
      case 'export':
        if (ready) void shareExport(message.name, message.mime, message.data);
        break;
    }
  }

  function retry() {
    setFailure('');
    setReady(false);
    setStatus(undefined);
    setOffline(false);
    path.current = '/';
    hasHistory.current = false;
    hasDialog.current = false;
    setPage((old) => ({ uri: sessionOpened.current ? workspaceUri(origin) : uri, attempt: old.attempt + 1 }));
  }

  const hostState = offline ? 'Host offline' : status ? !status.connected ? 'Feed offline'
    : status.source === 'fixture' ? `${status.mode} · Fixture` : `${status.mode} · MT5`
    : ready ? 'Host connected' : 'Connecting';

  return <View style={[styles.screen, { paddingBottom: insets.bottom }]}>
    <Stack.Screen options={{
      headerTitle: () => <View>
        <Text accessibilityRole="header" style={type.brand}>ChartFinance</Text>
        <Text style={[type.caption, status?.mode === 'Live' && styles.live]}>{hostState}</Text>
      </View>,
      headerRight: () => <Pressable accessibilityRole="button" accessibilityLabel="Host settings" onPress={showHost}
        style={({ pressed }) => [styles.host, pressed && styles.pressed]}>
        <MaterialIcons name="dns" size={sizing.icon} color={colors.mint} aria-hidden />
        <Text style={type.label}>Host</Text>
      </Pressable>,
    }} />
    <WebView key={page.attempt} ref={browser} source={source} style={styles.browser} originWhitelist={['*']}
      allowFileAccess={false} allowFileAccessFromFileURLs={false} allowUniversalAccessFromFileURLs={false}
      javaScriptCanOpenWindowsAutomatically={false} setSupportMultipleWindows
      thirdPartyCookiesEnabled={false} mixedContentMode="never" webviewDebuggingEnabled={false}
      onShouldStartLoadWithRequest={(request) => isWorkspaceUrl(request.url, origin)}
      onOpenWindow={({ nativeEvent }) => {
        // Preserve the chart's attribution link without forwarding host-specific tracking parameters.
        const attribution = 'https://www.tradingview.com/';
        if (nativeEvent.targetUrl.startsWith(attribution)) {
          void Linking.openURL(attribution).catch(() => Alert.alert('Could not open TradingView'));
        }
      }}
      onNavigationStateChange={(state) => { hasHistory.current = state.canGoBack; }}
      onMessage={onMessage}
      onError={() => setFailure('Could not reach the workspace. Check the Windows host and your connection.')}
      onHttpError={(event) => {
        if (isWorkspaceUrl(event.nativeEvent.url, origin)) setFailure('The Windows host could not open this page.');
      }}
      onRenderProcessGone={() => setFailure('Android stopped the workspace renderer. Retry to reopen it.')}
    />
    {(!ready || !!failure) && <View style={styles.overlay}>
      {failure ? <>
        <MaterialIcons name="cloud-off" size={32} color={colors.quiet} aria-hidden />
        <Text selectable accessibilityRole="alert" style={styles.feedback}>{failure}</Text>
        <Pressable accessibilityRole="button" onPress={retry} style={({ pressed }) => [styles.host, pressed && styles.pressed]}>
          <Text style={type.label}>Retry workspace</Text>
        </Pressable>
      </> : <>
        <ActivityIndicator color={colors.mint} />
        <Text accessibilityLiveRegion="polite" style={type.body}>Opening your workspace…</Text>
      </>}
    </View>}
  </View>;
}

const styles = StyleSheet.create({
  screen: { flex: 1, backgroundColor: colors.background },
  browser: { flex: 1, backgroundColor: colors.background },
  host: { paddingHorizontal: spacing.md, minHeight: sizing.touch, justifyContent: 'center',
    flexDirection: 'row', alignItems: 'center', gap: spacing.sm, borderRadius: radius.field },
  pressed: { backgroundColor: colors.surfaceLight },
  live: { color: colors.warning },
  overlay: { ...StyleSheet.absoluteFill, alignItems: 'center', justifyContent: 'center', padding: spacing.xxl,
    gap: spacing.lg, backgroundColor: colors.background },
  feedback: { ...type.body, textAlign: 'center', maxWidth: sizing.content },
});
