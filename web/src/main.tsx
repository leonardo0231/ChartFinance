import { createRoot } from 'react-dom/client'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { Activity, LockKeyhole } from 'lucide-react'
import { connectSession, message } from './api'
import { MarketFeed } from './features/market'
import { App } from './App'
import { hasMobileBridge, observeMobileDialogs, postMobile } from './mobile'
import './styles.css'

const client = new QueryClient({ defaultOptions: { queries: { retry: false, refetchOnWindowFocus: false } } })
const root = createRoot(document.getElementById('root')!)
async function start() {
  if (import.meta.env.MODE === 'mobile') {
    document.documentElement.classList.add('mobile-workspace')
    if (hasMobileBridge()) document.documentElement.classList.add('native-host')
    await import('../../mobile/workspace/glass.css')
  }
  root.render(<div className="boot" role="status"><Activity size={24} aria-hidden="true"/> Opening workspace…</div>)
  try {
    await connectSession()
    root.render(<QueryClientProvider client={client}><MarketFeed><App/></MarketFeed></QueryClientProvider>)
    if (import.meta.env.MODE === 'mobile') {
      observeMobileDialogs()
      postMobile({ type: 'ready' })
    }
  } catch (error) {
    root.render(<div className="boot"><div className="boot-card"><LockKeyhole size={28} aria-hidden="true"/>
      <h1>{import.meta.env.MODE === 'mobile' ? 'Connect to ChartFinance' : 'Open ChartFinance locally'}</h1>
      <p role="alert">{message(error)}</p>
      {import.meta.env.MODE === 'mobile' ? <p>Open Connection in ChartFinance to enter a fresh pairing code.</p> :
        <p>Run <code>scripts/start.ps1</code> to open an authorized tab.</p>}
    </div></div>)
  }
}

void start()

