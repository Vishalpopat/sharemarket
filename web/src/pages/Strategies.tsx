import { useState } from 'react'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import clsx from 'clsx'
import { Play } from 'lucide-react'
import { api, fmt, type Stats } from '../api'
import { Badge, Button, Card, Empty, Stat } from '../components/ui'
import { EquityChart } from '../components/PriceChart'
import { PatternsPanel } from './Patterns'

function tone(v?: number) {
  return v == null ? undefined : v >= 0 ? 'up' : 'down'
}

function StatsRow({ s }: { s: Stats }) {
  return (
    <>
      <td className="num px-3 py-2 text-right">{s.trades}</td>
      <td className="num px-3 py-2 text-right">{fmt.pct(s.win_rate)}</td>
      <td className={clsx('num px-3 py-2 text-right', (s.avg_r ?? 0) >= 0 ? 'text-up' : 'text-down')}>{fmt.r(s.avg_r)}</td>
      <td className="num px-3 py-2 text-right">{fmt.n(s.profit_factor)}</td>
      <td className="num px-3 py-2 text-right">{s.max_drawdown_r != null ? `${s.max_drawdown_r.toFixed(1)}R` : '–'}</td>
    </>
  )
}

type Tab = 'patterns' | 'builtin' | 'forward'

export default function StrategiesPage() {
  const [tab, setTab] = useState<Tab>('patterns')
  return (
    <div className="space-y-5">
      <div className="flex flex-wrap items-center gap-3">
        <h1 className="text-xl font-semibold">Strategy lab</h1>
        <div className="flex rounded-lg border border-line p-0.5 text-sm">
          {(
            [
              ['patterns', 'Discovered patterns'],
              ['builtin', 'Built-in strategies'],
              ['forward', 'Live forward test'],
            ] as [Tab, string][]
          ).map(([k, l]) => (
            <button
              key={k}
              onClick={() => setTab(k)}
              className={clsx('rounded-md px-3 py-1', tab === k ? 'bg-panel-2 text-text' : 'text-muted hover:text-text')}
            >
              {l}
            </button>
          ))}
        </div>
      </div>
      {tab === 'patterns' && <PatternsPanel />}
      {tab === 'builtin' && <BuiltinStrategies />}
      {tab === 'forward' && <ForwardTest />}
    </div>
  )
}

function BuiltinStrategies() {
  const qc = useQueryClient()
  const list = useQuery({ queryKey: ['strategies'], queryFn: api.strategies })
  const [selected, setSelected] = useState<string | null>(null)
  const run = useMutation({
    mutationFn: () => api.runBacktests(),
    onSuccess: () => setTimeout(() => qc.invalidateQueries({ queryKey: ['strategies'] }), 30000),
  })

  return (
    <div className="space-y-5">
      <div className="flex flex-wrap items-center gap-3">
        <span className="text-sm text-muted">
          The 8 built-in rule strategies, backtested on the underlying across your watchlist, with costs, in R multiples.
        </span>
        <div className="ml-auto">
          <Button onClick={() => run.mutate()} disabled={run.isPending}>
            <Play size={14} /> Re-run all backtests
          </Button>
        </div>
      </div>

      {list.isLoading && <Empty>Loading…</Empty>}
      {list.data && (
        <Card className="overflow-x-auto">
          <table className="w-full min-w-[720px] text-sm">
            <thead className="text-left text-xs uppercase text-muted">
              <tr className="border-b border-line">
                <th className="px-3 py-2">Strategy</th>
                <th className="px-3 py-2">Style</th>
                <th className="px-3 py-2 text-right">Trades</th>
                <th className="px-3 py-2 text-right">Win</th>
                <th className="px-3 py-2 text-right">Exp.</th>
                <th className="px-3 py-2 text-right">PF</th>
                <th className="px-3 py-2 text-right">Max DD</th>
                <th className="px-3 py-2 text-right">Recent exp.</th>
              </tr>
            </thead>
            <tbody>
              {list.data.map((s) => (
                <tr
                  key={s.name}
                  onClick={() => setSelected(s.name)}
                  className={clsx('cursor-pointer border-b border-line/50 hover:bg-panel-2', selected === s.name && 'bg-panel-2')}
                >
                  <td className="px-3 py-2">
                    <div className="font-medium">{fmt.label(s.name)}</div>
                    <div className="text-xs text-muted">{s.description}</div>
                  </td>
                  <td className="px-3 py-2">
                    <Badge tone="accent">{s.style}</Badge>
                  </td>
                  <StatsRow s={s.overall} />
                  <td className={clsx('num px-3 py-2 text-right', (s.recent.avg_r ?? 0) >= 0 ? 'text-up' : 'text-down')}>
                    {fmt.r(s.recent.avg_r)}
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </Card>
      )}

      {selected && <StrategyDetailView name={selected} />}
    </div>
  )
}

function StrategyDetailView({ name }: { name: string }) {
  const q = useQuery({ queryKey: ['strategy', name], queryFn: () => api.strategy(name) })
  if (!q.data) return <Empty>Loading {fmt.label(name)}…</Empty>
  const d = q.data
  const o = d.overall
  return (
    <div className="space-y-4">
      <Card className="p-4">
        <div className="mb-3 flex flex-wrap items-baseline gap-3">
          <h2 className="text-lg font-semibold">{fmt.label(d.name)}</h2>
          <span className="text-xs text-muted">computed {fmt.time(d.computed_at)}</span>
        </div>
        <div className="mb-4 grid grid-cols-3 gap-3 sm:grid-cols-6">
          <Stat label="Trades" value={o.trades} />
          <Stat label="Win rate" value={fmt.pct(o.win_rate)} />
          <Stat label="Expectancy" value={fmt.r(o.avg_r)} tone={tone(o.avg_r)} />
          <Stat label="Avg win" value={fmt.r(o.avg_win_r)} tone="up" />
          <Stat label="Avg loss" value={fmt.r(o.avg_loss_r)} tone="down" />
          <Stat label="T1 hit" value={fmt.pct(o.t1_hit_rate)} />
        </div>
        <div className="mb-1 text-xs text-muted">Cumulative R (all symbols, by exit time)</div>
        <EquityChart points={d.equity_curve} />
      </Card>

      <div className="grid gap-4 lg:grid-cols-2">
        <BreakdownTable title="By symbol" rows={d.by_symbol} />
        <BreakdownTable title="By regime (trend · volatility)" rows={d.by_regime} />
      </div>

      <Card className="overflow-x-auto">
        <div className="px-3 pt-3 text-sm font-semibold">Recent trades</div>
        <table className="w-full min-w-[720px] text-sm">
          <thead className="text-left text-xs uppercase text-muted">
            <tr className="border-b border-line">
              <th className="px-3 py-2">Symbol</th>
              <th className="px-3 py-2">Side</th>
              <th className="px-3 py-2">Entry time</th>
              <th className="px-3 py-2 text-right">Entry</th>
              <th className="px-3 py-2 text-right">Stop</th>
              <th className="px-3 py-2 text-right">Exit</th>
              <th className="px-3 py-2">Exit reason</th>
              <th className="px-3 py-2 text-right">R</th>
            </tr>
          </thead>
          <tbody>
            {d.trades.slice(0, 100).map((t, i) => (
              <tr key={i} className="border-b border-line/40">
                <td className="px-3 py-1.5">{t.symbol}</td>
                <td className="px-3 py-1.5">
                  <Badge tone={t.direction === 1 ? 'up' : 'down'}>{t.direction === 1 ? 'CE' : 'PE'}</Badge>
                </td>
                <td className="px-3 py-1.5 text-muted">{fmt.time(t.entry_time)}</td>
                <td className="num px-3 py-1.5 text-right">{fmt.n(t.entry)}</td>
                <td className="num px-3 py-1.5 text-right">{fmt.n(t.stop)}</td>
                <td className="num px-3 py-1.5 text-right">{fmt.n(t.exit)}</td>
                <td className="px-3 py-1.5 text-muted">{t.exit_reason}</td>
                <td className={clsx('num px-3 py-1.5 text-right', t.r >= 0 ? 'text-up' : 'text-down')}>{fmt.r(t.r)}</td>
              </tr>
            ))}
          </tbody>
        </table>
      </Card>
    </div>
  )
}

function BreakdownTable({ title, rows }: { title: string; rows: Record<string, Stats> }) {
  return (
    <Card className="overflow-x-auto">
      <div className="px-3 pt-3 text-sm font-semibold">{title}</div>
      <table className="w-full text-sm">
        <thead className="text-left text-xs uppercase text-muted">
          <tr className="border-b border-line">
            <th className="px-3 py-2" />
            <th className="px-3 py-2 text-right">N</th>
            <th className="px-3 py-2 text-right">Win</th>
            <th className="px-3 py-2 text-right">Exp.</th>
            <th className="px-3 py-2 text-right">PF</th>
            <th className="px-3 py-2 text-right">DD</th>
          </tr>
        </thead>
        <tbody>
          {Object.entries(rows)
            .sort((a, b) => (b[1].avg_r ?? 0) - (a[1].avg_r ?? 0))
            .map(([k, s]) => (
              <tr key={k} className="border-b border-line/40">
                <td className="px-3 py-1.5">{k.replace('|', ' · ')}</td>
                <StatsRow s={s} />
              </tr>
            ))}
        </tbody>
      </table>
    </Card>
  )
}

function ForwardTest() {
  const q = useQuery({ queryKey: ['forward-test'], queryFn: api.forwardTest, refetchInterval: 300000 })
  if (!q.data) return null
  const { summary: s, by_confidence: rows } = q.data
  return (
    <Card className="p-4">
      <div className="mb-1 text-sm font-semibold">Live forward test</div>
      <p className="mb-3 text-xs text-muted">
        Every suggestion the scanner shows is logged in the background and marked against later candles. This is the honest
        check: does a stated confidence actually win that often in live markets? (Not listed in your journal.)
      </p>
      {s.closed === 0 ? (
        <div className="text-sm text-muted">No closed suggestions yet: results appear as scanned setups play out.</div>
      ) : (
        <>
          <div className="mb-3 grid grid-cols-2 gap-3 sm:grid-cols-4">
            <Stat label="Closed suggestions" value={s.closed} />
            <Stat label="Live win rate" value={fmt.pct(s.win_rate)} />
            <Stat label="Avg stated confidence" value={fmt.pct(s.avg_confidence)} />
            <Stat label="Live avg R" value={fmt.r(s.avg_r)} tone={(s.avg_r ?? 0) >= 0 ? 'up' : 'down'} />
          </div>
          <table className="w-full text-sm">
            <thead className="text-left text-xs uppercase text-muted">
              <tr className="border-b border-line">
                <th className="px-3 py-1.5">Stated confidence</th>
                <th className="px-3 py-1.5 text-right">N</th>
                <th className="px-3 py-1.5 text-right">Avg stated</th>
                <th className="px-3 py-1.5 text-right">Actual win rate</th>
                <th className="px-3 py-1.5 text-right">Avg R</th>
              </tr>
            </thead>
            <tbody>
              {rows.map((b) => (
                <tr key={b.range} className="border-b border-line/40">
                  <td className="px-3 py-1.5">{b.range}</td>
                  <td className="num px-3 py-1.5 text-right">{b.n}</td>
                  <td className="num px-3 py-1.5 text-right">{fmt.pct(b.stated)}</td>
                  <td className={clsx('num px-3 py-1.5 text-right', b.actual_win_rate >= b.stated - 0.05 ? 'text-up' : 'text-down')}>
                    {fmt.pct(b.actual_win_rate)}
                  </td>
                  <td className={clsx('num px-3 py-1.5 text-right', b.avg_r >= 0 ? 'text-up' : 'text-down')}>{fmt.r(b.avg_r)}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </>
      )}
    </Card>
  )
}
