import { Button, Host } from '@expo/ui';
import MaterialIcons from '@expo/vector-icons/MaterialIcons';
import { LinearGradient } from 'expo-linear-gradient';
import { router } from 'expo-router';
import { useEffect, useRef, useState } from 'react';
import {
  ActivityIndicator, KeyboardAvoidingView, Pressable, ScrollView, StyleSheet, Text, TextInput, View,
} from 'react-native';
import { useSafeAreaInsets } from 'react-native-safe-area-context';
import { useConnection } from '@/components/connection-provider';
import { colors, radius, sizing, spacing, type } from '@/theme';
import { checkHost, parseOrigin, parseTicket, USB_ORIGIN } from '@/utils/host';

const candles = [
  { low: 4, open: 14, close: 29, high: 39 }, { low: 13, open: 27, close: 45, high: 53 },
  { low: 18, open: 47, close: 30, high: 60 }, { low: 23, open: 32, close: 58, high: 66 },
  { low: 40, open: 55, close: 69, high: 83 }, { low: 45, open: 72, close: 59, high: 80 },
  { low: 57, open: 60, close: 80, high: 91 }, { low: 65, open: 76, close: 98, high: 111 },
  { low: 78, open: 96, close: 112, high: 123 }, { low: 80, open: 114, close: 99, high: 125 },
  { low: 92, open: 101, close: 123, high: 135 },
];

function GlassArtwork() {
  return <View aria-hidden style={styles.artwork}>
    <LinearGradient colors={[colors.surface, colors.background, colors.surfaceLight]} start={{ x: 0.1, y: 1 }}
      end={{ x: 0.9, y: 0 }} style={StyleSheet.absoluteFill} />
    <View style={styles.chartFrame}>
      {[20, 45, 70, 95].map((bottom) => <View key={bottom} style={[styles.gridLine, { bottom }]} />)}
      {candles.map(({ low, open, close, high }, index) => {
        const fill = close > open ? colors.mint : colors.blue;
        return <View style={styles.candleSlot} key={index}>
          <View style={[styles.wick, { bottom: low, height: high - low, backgroundColor: fill }]} />
          <View style={[styles.candle, { bottom: Math.min(open, close), height: Math.abs(close - open), backgroundColor: fill }]} />
        </View>;
      })}
    </View>
    <LinearGradient colors={[colors.background, colors.none]} start={{ x: 0, y: 0.6 }}
      end={{ x: 1, y: 0.6 }} style={StyleSheet.absoluteFill} />
    <View style={styles.artworkIcon}><MaterialIcons name="candlestick-chart" size={26} color={colors.mint} /></View>
  </View>;
}

export function PairingScreen() {
  const insets = useSafeAreaInsets();
  const { hydrated, savedOrigin, draftOrigin, notice, connect } = useConnection();
  const [address, setAddress] = useState<string>();
  const [ticket, setTicket] = useState('');
  const [error, setError] = useState('');
  const [busy, setBusy] = useState(false);
  const request = useRef<AbortController | null>(null);
  const originInput = address ?? (draftOrigin || savedOrigin);

  useEffect(() => () => request.current?.abort(), []);

  async function submit() {
    if (request.current) return;
    setError('');
    let origin: string;
    let code: string | undefined;
    try {
      origin = parseOrigin(originInput);
      code = ticket.trim() || origin !== savedOrigin || notice ? parseTicket(ticket) : undefined;
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : 'Check the host address and pairing code.');
      return;
    }
    const abort = new AbortController();
    request.current = abort;
    const timeout = setTimeout(() => abort.abort(), 6500);
    setBusy(true);
    try {
      await checkHost(origin, abort.signal);
      connect(origin, code);
      setTicket('');
      router.replace('/workspace');
    } catch (reason) {
      if (request.current !== abort) return;
      const unavailable = abort.signal.aborted || reason instanceof TypeError || reason instanceof SyntaxError;
      setError(unavailable ? 'Could not reach the mobile host. Check the address and your network connection.'
        : reason instanceof Error ? reason.message : 'Could not connect to the mobile host.');
    } finally {
      clearTimeout(timeout);
      if (request.current === abort) {
        request.current = null;
        setBusy(false);
      }
    }
  }

  return <KeyboardAvoidingView style={styles.screen} behavior="height">
    <ScrollView keyboardShouldPersistTaps="handled" contentInsetAdjustmentBehavior="automatic"
      contentContainerStyle={[styles.scroll, { paddingTop: insets.top + spacing.xl, paddingBottom: insets.bottom + spacing.xl }]}>
      <View style={styles.content}>
        <View style={styles.brand} accessibilityRole="header">
          <View style={styles.brandMark} aria-hidden><MaterialIcons name="show-chart" size={22} color={colors.mint} /></View>
          <Text style={type.brand}>ChartFinance</Text>
        </View>
        <View style={styles.intro}>
          <GlassArtwork />
          <Text accessibilityRole="header" style={type.display}>Connect your workspace</Text>
          <Text style={type.body}>Use your Windows ChartFinance host to view markets, run research, and manage MT5 trading.</Text>
        </View>
        <View style={styles.panel}>
          <View style={styles.fieldGroup}>
            <Text style={type.label}>Host address</Text>
            <TextInput accessibilityLabel="Host address" testID="host-address" style={styles.input} value={originInput}
              placeholder="https://your-host.example" placeholderTextColor={colors.quiet} keyboardType="url"
              autoCapitalize="none" autoCorrect={false} editable={!busy && hydrated} onChangeText={setAddress} />
            {originInput !== USB_ORIGIN && <Host matchContents colorScheme="dark" style={styles.usb}>
              <Button label="Use USB address" variant="text" onPress={() => setAddress(USB_ORIGIN)} disabled={busy} />
            </Host>}
          </View>
          <View style={styles.fieldGroup}>
            <Text style={type.label}>Pairing code</Text>
            <TextInput accessibilityLabel="Pairing code" testID="pairing-code" style={styles.input} value={ticket}
              placeholder="Paste the code from Windows" placeholderTextColor={colors.quiet} autoCapitalize="none"
              autoCorrect={false} autoComplete="off" secureTextEntry editable={!busy && hydrated}
              onChangeText={setTicket} onSubmitEditing={submit} />
            <Text style={type.caption}>A code expires 90 seconds after it is issued.</Text>
          </View>
          {!!(error || notice) && <Text selectable accessibilityRole="alert" accessibilityLiveRegion="polite"
            style={styles.error}>{error || notice}</Text>}
          <Pressable accessibilityRole="button" accessibilityState={{ disabled: busy || !hydrated, busy }}
            testID="connect-workspace" disabled={busy || !hydrated} onPress={submit}
            style={({ pressed }) => [styles.primary, pressed && styles.primaryPressed]}>
            {busy ? <ActivityIndicator color={colors.ink} /> : <MaterialIcons name="link" size={sizing.icon} color={colors.ink} aria-hidden />}
            <Text style={type.button}>{busy ? 'Connecting…' : savedOrigin && originInput === savedOrigin && !ticket.trim() && !notice
              ? 'Open workspace' : 'Connect workspace'}</Text>
          </Pressable>
        </View>
        <View style={styles.footer}>
          <MaterialIcons name="lock-outline" size={sizing.icon} color={colors.quiet} aria-hidden />
          <Text style={[type.caption, styles.footerText]}>Broker sign-in and automated orders run on your Windows MT5 terminal.</Text>
        </View>
      </View>
    </ScrollView>
  </KeyboardAvoidingView>;
}

const styles = StyleSheet.create({
  screen: { flex: 1, backgroundColor: colors.background },
  scroll: { alignItems: 'center', paddingHorizontal: spacing.xl },
  content: { width: '100%', maxWidth: sizing.content, gap: spacing.xxl },
  brand: { minHeight: sizing.touch, flexDirection: 'row', alignItems: 'center', gap: spacing.md },
  brandMark: { width: 36, height: 36, backgroundColor: colors.surfaceLight, borderColor: colors.border,
    borderWidth: StyleSheet.hairlineWidth, borderRadius: radius.field, alignItems: 'center', justifyContent: 'center' },
  intro: { gap: spacing.sm },
  artwork: { height: 144, overflow: 'hidden', borderRadius: radius.panel, borderCurve: 'continuous',
    borderWidth: StyleSheet.hairlineWidth, borderColor: colors.border, backgroundColor: colors.surface, marginBottom: spacing.lg },
  artworkIcon: { position: 'absolute', bottom: spacing.lg, left: spacing.lg, width: sizing.touch, height: sizing.touch,
    alignItems: 'center', justifyContent: 'center', borderRadius: radius.field, borderWidth: StyleSheet.hairlineWidth,
    borderColor: colors.border, backgroundColor: colors.surfaceLight },
  chartFrame: { position: 'absolute', bottom: 0, right: spacing.md, left: spacing.xl, height: '100%', flexDirection: 'row' },
  gridLine: { position: 'absolute', left: 0, right: 0, height: StyleSheet.hairlineWidth, backgroundColor: colors.borderSoft },
  candleSlot: { flex: 1, alignItems: 'center', opacity: 0.8 },
  wick: { position: 'absolute', width: 1 },
  candle: { position: 'absolute', width: '47%', borderRadius: 2 },
  panel: { padding: spacing.lg, gap: spacing.lg, borderRadius: radius.panel, borderCurve: 'continuous',
    borderWidth: StyleSheet.hairlineWidth, borderColor: colors.border, backgroundColor: colors.surface },
  fieldGroup: { gap: spacing.sm },
  input: { ...type.body, color: colors.text, minHeight: sizing.touch, paddingHorizontal: spacing.md,
    paddingVertical: spacing.sm, borderRadius: radius.field, borderWidth: 1,
    borderColor: colors.border, backgroundColor: colors.field },
  usb: { alignSelf: 'flex-start', minHeight: sizing.touch },
  primary: { flexDirection: 'row', justifyContent: 'center', alignItems: 'center', gap: spacing.sm,
    minHeight: sizing.touch, padding: spacing.md, borderRadius: radius.field, backgroundColor: colors.mint },
  primaryPressed: { backgroundColor: colors.mintPressed },
  error: { ...type.caption, color: colors.danger },
  footer: { flexDirection: 'row', gap: spacing.sm, alignItems: 'flex-start', paddingHorizontal: spacing.xs },
  footerText: { flex: 1 },
});
