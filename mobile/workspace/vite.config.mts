import desktop from '../../web/vite.config'
import { fileURLToPath } from 'node:url'

export default {
  ...desktop,
  root: fileURLToPath(new URL('../../web', import.meta.url)),
  mode: 'mobile',
  plugins: [
    ...(desktop.plugins ?? []),
    {
      name: 'chartfinance-touch-editor',
      enforce: 'pre',
      transform(_source: string, id: string) {
        if (id.endsWith('/features/monaco-runtime.ts')) return 'export const monaco = undefined'
      },
    },
  ],
  build: { outDir: fileURLToPath(new URL('../workspace-dist', import.meta.url)), emptyOutDir: true },
}
