import { useState } from 'react'
import { Link } from 'react-router-dom'
import { useQuery } from '@tanstack/react-query'
import clsx from 'clsx'
import { api, fmt, type Pick, type SignalRow } from '../api'
import { Badge, Card, Empty, Stat } from '../components/ui'
import { CheckList, CheckSummary, StructureInfo } from '../components/Checks'
import { PayoffPanel } from '../components/Payoff'
import { PaperTradeForm } from './Signals'

export function PicksPanel() {
  const q = useQuery({ queryKey: ['picks'], queryFn: api.picks, refetchInterval: 300000 })
  const [open, setOpen] = useState<string | null>(null)
  const [setup, setSetup] = useState<string>('all')

  if (q.isLoading) return <Empty>Ranking all F&O stocks… (first load after a restart can take a minute)</Empty>
  if (q.isError || !q.data) return <Empty>Couldn't load monthly picks.</Empty>
  const d = q.data
  if (!d.as_of) return <Empty>Not enough price history to rank stocks yet.</Empty>
  const picks = d.picks.filter((p) => setup === 'all' || p.setups.includes(setup))

  return (
    <div className="space-y-4">
      <Card className="space-y-2 p-4">
        <div className="text-sm font-semibold">Monthly picks · ranked {d.as_of}</div>
        <p className="text-xs text-muted">
          Each month-end, all {d.universe_size} F&O stocks are ranked by three setups that held up on NSE data in both 2006-15 and
          2016-26: <b>12-1 month momentum</b>, <b>closeness to the 52-week high</b> and <b>the strongest sector</b>. The top
          names are held about {d.hold_sessions} sessions ({d.sessions_since} have passed since this ranking). Only bullish (CE)
          picks: the bearish mirror of each lost money in our tests.
        </p>
        <div className="rounded-md border border-warn/40 bg-warn/10 px-3 py-2 text-xs text-warn">
          <b>Options caution:</b> the edge is in the <b>stock price</b>. Replaying these picks on real NSE option prices
          (2011-2026, point-in-time F&O list, after costs) shows buying the monthly CE <b>lost money</b> at every strike (about
          -0.06R to -0.19R per trade): premium decay ate the move. Consider the stock or future instead, or skip. Each card shows
          the exact replay numbers.
        </div>
        <div className="flex flex-wrap gap-1 text-xs">
          {[['all', 'All'], ...Object.entries(d.setups ?? {})].map(([k, l]) => (
            <button
              key={k}
              onClick={() => setSetup(k)}
              className={clsx('rounded-md border px-2 py-1', setup === k ? 'border-accent bg-accent/15' : 'border-line text-muted')}
            >
              {l}
            </button>
          ))}
          {d.best_sector && <span className="ml-2 self-center text-muted">Strongest sector: {d.best_sector}</span>}
        </div>
      </Card>

      {picks.length === 0 && <Empty>No picks for this filter.</Empty>}
      <div className="grid gap-3 lg:grid-cols-2">
        {picks.map((p) => (
          <PickCard key={p.symbol} p={p} expanded={open === p.symbol} onToggle={() => setOpen(open === p.symbol ? null : p.symbol)} />
        ))}
      </div>
    </div>
  )
}

function PickCard({ p, expanded, onToggle }: { p: Pick; expanded: boolean; onToggle: () => void }) {
  const o = p.option
  const blocked = p.risk && !p.risk.allowed
  return (
    <Card className={clsx('space-y-3 p-4', blocked && !expanded && 'opacity-70')}>
      <div className="flex flex-wrap items-center gap-2">
        <Link to={`/analyze/${encodeURIComponent(p.symbol)}`} className="text-lg font-semibold hover:text-accent">
          {p.symbol}
        </Link>
        <Badge tone="up">BUY CE</Badge>
        {p.setup_labels.map((l) => (
          <Badge key={l} tone="accent">
            {l}
          </Badge>
        ))}
        {p.sector && <span className="text-xs text-muted">{p.sector}</span>}
      </div>

      <div className="grid grid-cols-3 gap-3 rounded-lg bg-panel-2 p-3">
        <Stat label="12-1 momentum" value={`${p.momentum_12_1_pct >= 0 ? '+' : ''}${p.momentum_12_1_pct}%`} tone={p.momentum_12_1_pct >= 0 ? 'up' : 'down'} />
        <Stat label="Of 52-week high" value={`${p.pct_of_52w_high}%`} />
        <Stat label="6-month return" value={`${p.ret_6m_pct >= 0 ? '+' : ''}${p.ret_6m_pct}%`} tone={p.ret_6m_pct >= 0 ? 'up' : 'down'} />
      </div>

      <div className="space-y-1 text-xs">
        {p.setups.map((k, i) => {
          const r = p.research[k]
          return (
            <div key={k} className="text-muted">
              <b className="text-text">{p.setup_labels[i]}:</b>{' '}
              {r ? `${fmt.pct(r.win_rate)} of picks rose, +${r.avg_ret_pct.toFixed(1)}% average over ~20 sessions (2016-26, ${r.months} months), positive in ${r.years_positive} years` : 'research stats unavailable'}
            </div>
          )
        })}
      </div>

      {o && (
        <div className="num text-sm">
          {fmt.n(o.strike, 0)} {o.option_type} · {fmt.date(o.expiry)} · premium ~{fmt.n(o.premium_entry)} · lot {o.lot_size || '–'} ·{' '}
          {o.lots ? `${o.lots} lot${o.lots > 1 ? 's' : ''}` : 'cannot size within your risk %'}
        </div>
      )}
      <CheckSummary checks={p.checks} risk={p.risk} />

      <button onClick={onToggle} className="text-xs text-accent underline">
        {expanded ? 'Hide details' : 'Details & virtual trade'}
      </button>
      {expanded && (
        <div className="space-y-3">
          <ul className="space-y-1 text-xs">
            {p.reasons.map((r) => (
              <li key={r}>• {r}</li>
            ))}
          </ul>
          {o && <StructureInfo o={o} />}
          {o?.payoff && <PayoffPanel set={o.payoff} preferSpread={o.structure === 'debit_spread'} />}
          <CheckList checks={p.checks} risk={p.risk} />
          <PaperTradeForm row={p as unknown as SignalRow} />
        </div>
      )}
    </Card>
  )
}
