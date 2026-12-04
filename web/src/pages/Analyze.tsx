import { useMemo, useState } from 'react'
import { useNavigate, useParams } from 'react-router-dom'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import clsx from 'clsx'
import { Plus, RefreshCw } from 'lucide-react'
import { api, fmt, type SignalRow, type Snapshot } from '../api'
import { Badge, Button, Card, Empty, Stat } from '../components/ui'
import { PriceChart, type Level } from '../components/PriceChart'
import { SymbolPicker } from '../components/SymbolPicker'
import { SignalCard, SignalDetail } from './Signals'

export default function AnalyzePage() {
  const { symbol = '' } = useParams()
  const navigate = useNavigate()
  const qc = useQueryClient()
  const sym = symbol.toUpperCase()
  const [selected, setSelected] = useState<SignalRow | null>(null)
  const [interval, setInterval] = useState('1d')

  const a = useQuery({ queryKey: ['analyze', sym], queryFn: () => api.analyze(sym), enabled: !!sym, staleTime: 60_000 })
  const chart = useQuery({ queryKey: ['chart', sym, interval], queryFn: () => api.chart(sym, interval), enabled: !!sym })
  const settings = useQuery({ queryKey: ['settings'], queryFn: api.settings })

  const addToWatchlist = useMutation({
    mutationFn: () => api.saveSettings({ extra_symbols: [...new Set([...(settings.data?.extra_symbols ?? []), sym])] }),
    onSuccess: () => {
      qc.invalidateQueries({ queryKey: ['settings'] })
      qc.invalidateQueries({ queryKey: ['analyze', sym] })
    },
  })

  // Show the top live setup's levels on the chart.
  const top = a.data?.setups[0]
  const levels: Level[] = useMemo(
    () =>
      top
        ? [
            { price: top.signal.entry, label: 'Entry', color: '#6d8cff' },
            { price: top.signal.stop, label: 'SL', color: '#ef4444' },
            { price: top.signal.target1, label: 'T1', color: '#22c55e', dashed: true },
            { price: top.signal.target2, label: 'T2', color: '#22c55e' },
          ]
        : [],
    [top],
  )

  const strategies = useMemo(
    () => [...(a.data?.strategies ?? [])].sort((x, y) => (y.overall.avg_r ?? -9) - (x.overall.avg_r ?? -9)),
    [a.data],
  )

  return (
    <div className="space-y-5">
      <div className="flex flex-wrap items-end gap-3">
        <div className="w-full max-w-md">
          <SymbolPicker onPick={(s) => navigate(`/analyze/${encodeURIComponent(s)}`)} placeholder="Analyze another symbol…" />
        </div>
        {a.data && (
          <div className="ml-auto flex gap-2">
            <Button variant="ghost" onClick={() => a.refetch()} disabled={a.isFetching}>
              <RefreshCw size={14} className={clsx(a.isFetching && 'animate-spin')} /> Refresh
            </Button>
            {!a.data.snapshot.in_watchlist && (
              <Button onClick={() => addToWatchlist.mutate()} disabled={addToWatchlist.isPending}>
                <Plus size={14} /> Add to watchlist
              </Button>
            )}
          </div>
        )}
      </div>

      {a.isLoading && <Empty>Analyzing {sym}: fetching data and backtesting every strategy on it…</Empty>}
      {a.isError && <Empty><span className="text-down">{(a.error as Error).message}</span></Empty>}

      {a.data && (
        <>
          <Header s={a.data.snapshot} />

          <Card className="p-3">
            <div className="mb-2 flex items-center gap-1 text-xs">
              {['5m', '15m', '1d'].map((i) => (
                <button
                  key={i}
                  onClick={() => setInterval(i)}
                  className={clsx('rounded px-2 py-0.5', interval === i ? 'bg-panel-2 text-text' : 'text-muted')}
                >
                  {i}
                </button>
              ))}
              {top && <span className="ml-auto text-muted">Lines: top setup ({fmt.label(top.signal.strategy)})</span>}
            </div>
            {chart.data ? <PriceChart data={chart.data} levels={levels} /> : <div className="h-[380px]" />}
          </Card>

          <section className="space-y-3">
            <h2 className="text-sm font-semibold">Live setups on {sym}</h2>
            {a.data.setups.length === 0 ? (
              <Empty>No strategy has a setup on the latest closed candles. Check again later, or look at the history below.</Empty>
            ) : (
              <div className="grid gap-4 sm:grid-cols-2 xl:grid-cols-3">
                {a.data.setups.map((r) => (
                  <SignalCard key={r.id} row={r} onClick={() => setSelected(r)} />
                ))}
              </div>
            )}
          </section>

          <Card className="overflow-x-auto">
            <div className="px-3 pt-3 text-sm font-semibold">How each strategy has done on {sym}</div>
            <div className="px-3 pb-2 text-xs text-muted">
              Backtested now on this symbol's history (daily ~6y, 5-min ~60 days), with costs, in R multiples.
            </div>
            <table className="w-full min-w-[720px] text-sm">
              <thead className="text-left text-xs uppercase text-muted">
                <tr className="border-b border-line">
                  <th className="px-3 py-2">Strategy</th>
                  <th className="px-3 py-2">Style</th>
                  <th className="px-3 py-2 text-right">Trades</th>
                  <th className="px-3 py-2 text-right">Win</th>
                  <th className="px-3 py-2 text-right">Exp.</th>
                  <th className="px-3 py-2 text-right">PF</th>
                  <th className="px-3 py-2 text-right">Recent exp.</th>
                  <th className="px-3 py-2 text-right">Long / Short exp.</th>
                </tr>
              </thead>
              <tbody>
                {strategies.map((st) => (
                  <tr key={st.name} className="border-b border-line/40">
                    <td className="px-3 py-1.5" title={st.description}>{fmt.label(st.name)}</td>
                    <td className="px-3 py-1.5"><Badge tone="accent">{st.style}</Badge></td>
                    <td className="num px-3 py-1.5 text-right">{st.overall.trades}</td>
                    <td className="num px-3 py-1.5 text-right">{fmt.pct(st.overall.win_rate)}</td>
                    <td className={clsx('num px-3 py-1.5 text-right', tone(st.overall.avg_r))}>{fmt.r(st.overall.avg_r)}</td>
                    <td className="num px-3 py-1.5 text-right">{fmt.n(st.overall.profit_factor)}</td>
                    <td className={clsx('num px-3 py-1.5 text-right', tone(st.recent.avg_r))}>{fmt.r(st.recent.avg_r)}</td>
                    <td className="num px-3 py-1.5 text-right">
                      <span className={tone(st.long.avg_r)}>{fmt.r(st.long.avg_r)}</span>
                      {' / '}
                      <span className={tone(st.short.avg_r)}>{fmt.r(st.short.avg_r)}</span>
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
            <div className="px-3 py-2 text-xs text-muted">
              Fewer than ~30 trades is a small sample: treat those numbers as a hint, not evidence.
            </div>
          </Card>
        </>
      )}

      {selected && <SignalDetail row={selected} onClose={() => setSelected(null)} />}
    </div>
  )
}

function tone(v?: number) {
  return v == null ? '' : v >= 0 ? 'text-up' : 'text-down'
}

function Header({ s }: { s: Snapshot }) {
  const chg = s.change_1d_pct ?? 0
  return (
    <Card className="p-4">
      <div className="mb-3 flex flex-wrap items-baseline gap-3">
        <h1 className="text-2xl font-semibold">{s.symbol}</h1>
        <span className="num text-xl">{fmt.n(s.spot)}</span>
        <span className={clsx('num text-sm', chg >= 0 ? 'text-up' : 'text-down')}>
          {chg >= 0 ? '+' : ''}
          {fmt.n(chg)}% (1d)
        </span>
        <Badge tone={s.trend === 'up' ? 'up' : s.trend === 'down' ? 'down' : 'muted'}>trend: {s.trend}</Badge>
        {s.fno ? <Badge tone="accent">F&O · lot {s.lot_size ?? '–'}</Badge> : <Badge tone="warn">no options</Badge>}
        {s.in_watchlist && <Badge>in watchlist</Badge>}
        <span className="ml-auto text-xs text-muted">last close {s.last_close_date}</span>
      </div>
      <div className="grid grid-cols-3 gap-3 sm:grid-cols-6 lg:grid-cols-9">
        <Stat label="5d" value={`${fmt.n(s.change_5d_pct)}%`} tone={(s.change_5d_pct ?? 0) >= 0 ? 'up' : 'down'} />
        <Stat label="1m" value={`${fmt.n(s.change_1m_pct)}%`} tone={(s.change_1m_pct ?? 0) >= 0 ? 'up' : 'down'} />
        <Stat label="RSI 14" value={fmt.n(s.rsi14, 0)} />
        <Stat label="ADX 14" value={fmt.n(s.adx14, 0)} hint="Above ~20 = trending" />
        <Stat label="ATR %" value={`${fmt.n(s.atr_pct)}%`} hint={`ATR ${fmt.n(s.atr14)}`} />
        <Stat label="HV 20" value={`${fmt.n(s.hv20_pct, 1)}%`} hint="20-day realised volatility, annualised" />
        <Stat label="vs EMA50" value={`${fmt.n((s.last_close / s.ema50 - 1) * 100)}%`} />
        <Stat label="From 52w high" value={`${fmt.n(s.from_52w_high_pct)}%`} />
        <Stat label="India VIX" value={fmt.n(s.india_vix)} />
      </div>
    </Card>
  )
}
