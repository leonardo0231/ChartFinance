import type { TextStyle } from 'react-native';

export const colors = {
  background: '#08151D',
  ink: '#071820',
  surface: '#12252F',
  surfaceLight: '#182E36',
  field: '#0C1B24',
  border: '#33505B',
  borderSoft: '#244049',
  text: '#EDF6F6',
  muted: '#ADC2C9',
  quiet: '#91ABB5',
  mint: '#9BF4CE',
  mintPressed: '#78DDB0',
  aqua: '#64D5D1',
  blue: '#527EF4',
  danger: '#FFABAF',
  warning: '#F9CD8D',
  none: 'transparent',
} as const;

export const spacing = { xs: 4, sm: 8, md: 12, lg: 16, xl: 20, xxl: 24, large: 32, section: 40 } as const;
export const radius = { field: 14, panel: 24, pill: 100 } as const;
export const sizing = { touch: 48, content: 480, icon: 18 } as const;

export const type = {
  display: { color: colors.text, fontSize: 32, fontWeight: '700', letterSpacing: -1.25 },
  title: { color: colors.text, fontSize: 22, fontWeight: '700', letterSpacing: -0.5 },
  body: { color: colors.muted, fontSize: 15, lineHeight: 23 },
  button: { color: colors.ink, fontSize: 16, fontWeight: '700' },
  label: { color: colors.text, fontSize: 14, fontWeight: '600' },
  caption: { color: colors.quiet, fontSize: 13, lineHeight: 19 },
  brand: { color: colors.text, fontSize: 16, fontWeight: '700', letterSpacing: 0.15 },
  mono: { color: colors.muted, fontSize: 13, fontFamily: 'monospace', fontVariant: ['tabular-nums'] },
} as const satisfies Record<string, TextStyle>;
