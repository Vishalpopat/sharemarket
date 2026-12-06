import { useState } from 'react'
import { NavLink, Route, Routes } from 'react-router-dom'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import clsx from 'clsx'
import { Activity, BookOpen, FlaskConical, Settings as SettingsIcon, ShieldCheck, Wallet } from 'lucide-react'
import { api, fmt } from './api'
import SignalsPage from './pages/Signals'
import StrategiesPage from './pages/Strategies'
import JournalPage from './pages/Journal'
import SettingsPage from './pages/Settings'
import AnalyzePage from './pages/Analyze'
import { AlertsBell } from './components/AlertsBell'
import PaperPage from './pages/Paper'

const NAV = [
  { to: '/', label: 'Signals', icon: Activity },
  { to: '/paper', label: 'Paper trades', icon: Wallet },
  { to: '/strategies', label: 'Strategy lab', icon: FlaskConical },
  { to: '/journal', label: 'Journal', icon: BookOpen },
  { to: '/settings', label: 'Settings', icon: SettingsIcon },
]

export default function App() {
  const status = useQuery({ queryKey: ['status'], queryFn: api.status, refetchInterval: 15000 })
  const s = status.data

  return (
    <div className="flex min-h-full flex-col">
      <header className="sticky top-0 z-10 border-b border-line bg-bg/90 backdrop-blur">
        <div className="mx-auto flex max-w-7xl flex-wrap items-center gap-x-6 gap-y-2 px-4 py-3">
          <div className="font-semibold tracking-tight">
            Options<span className="text-accent">Signal</span>
          </div>
          <nav className="flex flex-wrap gap-1">
            {NAV.map(({ to, label, icon: Icon }) => (
              <NavLink
                key={to}
                to={to}
                end={to === '/'}
                className={({ isActive }) =>
                  clsx('flex items-center gap-1.5 rounded-lg px-3 py-1.5 text-sm', isActive ? 'bg-panel-2 text-text' : 'text-muted hover:text-text')
                }
              >
                <Icon size={15} /> {label}
              </NavLink>
            ))}
          </nav>
          <div className="ml-auto flex items-center gap-3 text-xs text-muted">
            <span
              title={s?.read_only_message ?? 'This app only suggests trades; it never places real orders.'}
              className="flex items-center gap-1 rounded-md border border-up/40 bg-up/10 px-2 py-0.5 text-up"
            >
              <ShieldCheck size={13} /> Read-only · no real orders
            </span>
            <AlertsBell />
            {s && (
              <>
                <span className="flex items-center gap-1.5">
                  <span className={clsx('h-2 w-2 rounded-full', s.market_open ? 'bg-up' : 'bg-muted')} />
                  {s.market_open ? 'Market open' : 'Market closed'}
                </span>
                <span>data: {s.broker_label}</span>
                <span>scan: {fmt.time(s.scanned_at)}</span>
                {(s.scanning || s.backtesting) && <span className="text-warn">{s.scanning ? 'scanning…' : 'backtesting…'}</span>}
              </>
            )}
            {status.isError && <span className="text-down">backend offline</span>}
          </div>
        </div>
      </header>
      {s && !s.broker_logged_in && <BrokerLoginBanner broker={s.broker_label} />}
      {s?.source_error && (
        <div className="border-b border-down/40 bg-down/10 px-4 py-2 text-center text-sm">{s.source_error}</div>
      )}
      <main className="mx-auto w-full max-w-7xl flex-1 px-4 py-6">
        <Routes>
          <Route path="/" element={<SignalsPage />} />
          <Route path="/strategies" element={<StrategiesPage />} />
          <Route path="/journal" element={<JournalPage />} />
          <Route path="/settings" element={<SettingsPage />} />
          <Route path="/analyze/:symbol" element={<AnalyzePage />} />
          <Route path="/paper" element={<PaperPage />} />
        </Routes>
      </main>
      <footer className="border-t border-line px-4 py-3 text-center text-[11px] text-muted">
        Read-only: this app never places, modifies or cancels real orders; paper trades are local records only.
        Statistical suggestions from historical backtests, not financial advice. Option buyers also lose to theta and IV crush,
        which the underlying backtest does not capture. Always check the live option quote before entry.
      </footer>
    </div>
  )
}

function BrokerLoginBanner({ broker }: { broker: string }) {
  const qc = useQueryClient()
  const [code, setCode] = useState('')
  const login = useMutation({
    mutationFn: () => api.brokerLogin(code),
    onSuccess: () => {
      setCode('')
      qc.invalidateQueries({ queryKey: ['status'] })
    },
  })
  return (
    <div className="border-b border-warn/40 bg-warn/10">
      <form
        className="mx-auto flex max-w-7xl flex-wrap items-center gap-3 px-4 py-2 text-sm"
        onSubmit={(e) => {
          e.preventDefault()
          login.mutate()
        }}
      >
        <span>{broker} session expired. Enter today's code from your authenticator app:</span>
        <input
          value={code}
          onChange={(e) => setCode(e.target.value.replace(/\D/g, '').slice(0, 6))}
          inputMode="numeric"
          placeholder="123456"
          className="num w-24 rounded-md border border-line bg-panel-2 px-2 py-1 outline-none focus:border-accent"
        />
        <button disabled={code.length !== 6 || login.isPending} className="rounded-md bg-accent px-3 py-1 text-white disabled:opacity-50">
          Log in
        </button>
        {login.isError && <span className="text-down">{(login.error as Error).message}</span>}
      </form>
    </div>
  )
}
