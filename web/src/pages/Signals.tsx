import { useEffect, useMemo, useState } from 'react'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import clsx from 'clsx'
import { AlertTriangle, ArrowDownRight, ArrowDownWideNarrow, ArrowUpNarrowWide, ArrowUpRight, RefreshCw, X } from 'lucide-react'
import { api, fmt, type SignalRow, type Status } from '../api'
import { Badge, Button, Card, ConfidenceMeter, Empty, Stat } from '../components/ui'
import { PriceChart, type Level } from '../components/PriceChart'
import { CheckList, CheckSummary, PortfolioBar, StructureInfo } from '../components/Checks'
import { PayoffPanel } from '../components/Payoff'
import { PicksPanel } from './Picks'
import { SymbolPicker } from '../components/SymbolPicker'
import { Link, useNavigate } from 'react-router-dom'

type Filter = 'all' | 'intraday' | 'positional'

// Sort options for the suggestion list. `key` returns the value to sort by.
const SORTS = {
  rank: { label: 'Best overall (confidence × expectancy)', key: (r: SignalRow) => r.rank_score, descLabel: 'best first', ascLabel: 'worst first' },
  confidence: { label: 'Confidence', key: (r: SignalRow) => r.confidence.probability, descLabel: 'highest first', ascLabel: 'lowest first' },
  expectancy: { label: 'Expectancy (R)', key: (r: SignalRow) => r.confidence.expectancy_r, descLabel: 'highest first', ascLabel: 'lowest first' },
  sample: { label: 'Backtest sample size', key: (r: SignalRow) => r.confidence.symbol_trades, descLabel: 'most trades first', ascLabel: 'fewest first' },
  status: { label: 'Status (triggered / pending)', key: (r: SignalRow) => (r.status === 'triggered' ? 1 : 0), descLabel: 'triggered first', ascLabel: 'pending first' },
  newest: { label: 'Signal time', key: (r: SignalRow) => r.signal.bar_time, descLabel: 'newest first', ascLabel: 'oldest first' },
  symbol: { label: 'Symbol', key: (r: SignalRow) => r.signal.symbol, descLabel: 'Z → A', ascLabel: 'A → Z' },
  risk: { label: 'Stop distance (% of price)', key: (r: SignalRow) => r.signal.risk / r.signal.entry, descLabel: 'widest first', ascLabel: 'tightest first' },
  premium: { label: 'Premium per lot (₹)', key: (r: SignalRow) => (r.option ? r.option.premium_entry * (r.option.lot_size || 1) : Infinity), descLabel: 'costliest first', ascLabel: 'cheapest first' },
  confluence: { label: 'Strategies agreeing', key: (r: SignalRow) => r.confluence.length, descLabel: 'most first', ascLabel: 'fewest first' },
} satisfies Record<string, { label: string; key: (r: SignalRow) => number | string; descLabel: string; ascLabel: string }>
type SortKey = keyof typeof SORTS

function readPref(k: string): string | null {
  try {
    return localStorage.getItem(k)
  } catch {
    return null
  }
}
function writePref(k: string, v: string) {
  try {
    localStorage.setItem(k, v)
  } catch {
    /* storage unavailable: preference just isn't remembered */
  }
}

function Segmented<T extends string>({ label, value, onChange, options }: {
  label: string
  value: T
  onChange: (v: T) => void
  options: [T, string][]
}) {
  return (
    <div className="flex items-center gap-1.5">
      <span className="text-muted">{label}</span>
      <div className="flex rounded-md border border-line p-0.5">
        {options.map(([v, l]) => (
          <button
            key={v}
            onClick={() => onChange(v)}
            className={clsx('rounded px-2 py-0.5', value === v ? 'bg-panel-2 text-text' : 'text-muted hover:text-text')}
          >
            {l}
          </button>
        ))}
      </div>
    </div>
  )
}

export default function SignalsPage() {
  const qc = useQueryClient()
  const navigate = useNavigate()
  const [filter, setFilter] = useState<Filter>('all')
  const [selected, setSelected] = useState<SignalRow | null>(null)
  const q = useQuery({ queryKey: ['signals'], queryFn: api.signals, refetchInterval: 30000 })
  const status = useQuery({
    queryKey: ['status'],
    queryFn: api.status,
    refetchInterval: (query) => (query.state.data?.scanning || query.state.data?.backtesting ? 2000 : 15000),
  })
  const scan = useMutation({
    mutationFn: api.scan,
    onSuccess: () => qc.invalidateQueries({ queryKey: ['status'] }),
  })
  // Reload suggestions as soon as a scan finishes.
  const scannedAt = status.data?.scanned_at
  useEffect(() => {
    if (scannedAt) qc.invalidateQueries({ queryKey: ['signals'] })
  }, [scannedAt, qc])

  const [sortKey, setSortKey] = useState<SortKey>(() => (readPref('sig.sort') as SortKey) || 'rank')
  const [desc, setDesc] = useState(() => readPref('sig.desc') !== '0')
  const [statusF, setStatusF] = useState<'all' | 'triggered' | 'pending'>('all')
  const [sideF, setSideF] = useState<'all' | 'long' | 'short'>('all')
  const [confF, setConfF] = useState<'all' | 'High' | 'Medium' | 'Low'>('all')
  const [hideBlocked, setHideBlocked] = useState(() => readPref('sig.hideBlocked') === '1')
  const [view, setView] = useState<'setups' | 'picks'>(() => (readPref('sig.view') as 'setups' | 'picks') || 'setups')
  useEffect(() => {
    writePref('sig.hideBlocked', hideBlocked ? '1' : '0')
    writePref('sig.view', view)
  }, [hideBlocked, view])
  const portfolio = useQuery({ queryKey: ['portfolio'], queryFn: api.portfolio, refetchInterval: 30000 })
  useEffect(() => {
    writePref('sig.sort', sortKey)
    writePref('sig.desc', desc ? '1' : '0')
  }, [sortKey, desc])

  const all = q.data?.signals ?? []
  const rows = useMemo(() => {
    const filtered = all.filter(
      (r) =>
        (filter === 'all' || r.signal.style === filter) &&
        (statusF === 'all' || r.status === statusF) &&
        (sideF === 'all' || (sideF === 'long' ? r.signal.direction === 1 : r.signal.direction === -1)) &&
        (confF === 'all' || r.confidence.grade === confF) &&
        (!hideBlocked || !(r.blocked || (r.risk && !r.risk.allowed))),
    )
    const key = SORTS[sortKey].key
    return [...filtered].sort((a, b) => {
      const x = key(a)
      const y = key(b)
      const c = typeof x === 'string' ? x.localeCompare(y as string) : (x as number) - (y as number)
      return desc ? -c : c
    })
  }, [all, filter, statusF, sideF, confF, hideBlocked, sortKey, desc])
  const counts = useMemo(
    () => ({
      triggered: all.filter((r) => r.status === 'triggered').length,
      pending: all.filter((r) => r.status === 'pending').length,
      High: all.filter((r) => r.confidence.grade === 'High').length,
      Medium: all.filter((r) => r.confidence.grade === 'Medium').length,
      Low: all.filter((r) => r.confidence.grade === 'Low').length,
    }),
    [all],
  )

  return (
    <div className="space-y-5">
      <Card className="flex flex-wrap items-center gap-3 p-3">
        <span className="text-sm font-medium">Check any symbol</span>
        <div className="min-w-[260px] flex-1">
          <SymbolPicker onPick={(s) => navigate(`/analyze/${encodeURIComponent(s)}`)} placeholder="Type symbol or company, e.g. FED, Tata Motors" />
        </div>
        <span className="text-xs text-muted">Chart, live setups and each strategy's record on it; doesn't change your watchlist.</span>
      </Card>

      {portfolio.data && <PortfolioBar p={portfolio.data} />}

      <div className="flex rounded-lg border border-line p-0.5 text-sm w-fit">
        {(
          [
            ['setups', 'Trade setups'],
            ['picks', 'Monthly picks'],
          ] as const
        ).map(([k, l]) => (
          <button
            key={k}
            onClick={() => setView(k)}
            className={clsx('rounded-md px-3 py-1', view === k ? 'bg-panel-2 text-text' : 'text-muted hover:text-text')}
          >
            {l}
          </button>
        ))}
      </div>

      {view === 'picks' ? (
        <PicksPanel />
      ) : (
      <>
      <div className="flex flex-wrap items-center gap-3">
        <h1 className="text-xl font-semibold">Trade suggestions</h1>
        <div className="flex rounded-lg border border-line p-0.5 text-sm">
          {(['all', 'intraday', 'positional'] as Filter[]).map((f) => (
            <button
              key={f}
              onClick={() => setFilter(f)}
              className={clsx('rounded-md px-3 py-1 capitalize', filter === f ? 'bg-panel-2 text-text' : 'text-muted')}
            >
              {f}
            </button>
          ))}
        </div>
        <div className="ml-auto flex items-center gap-3 text-xs text-muted">
          <span className="num">{rows.length} of {all.length}</span>
          <Button variant="ghost" onClick={() => scan.mutate()} disabled={scan.isPending}>
            <RefreshCw size={14} className={clsx(scan.isPending && 'animate-spin')} /> Scan now
          </Button>
        </div>
      </div>

      <div className="flex flex-wrap items-center gap-x-4 gap-y-2 text-xs">
        <div className="flex items-center gap-1.5">
          <span className="text-muted">Sort</span>
          <select
            value={sortKey}
            onChange={(e) => setSortKey(e.target.value as SortKey)}
            className="rounded-md border border-line bg-panel-2 px-2 py-1 text-text outline-none focus:border-accent"
          >
            {Object.entries(SORTS).map(([k, v]) => (
              <option key={k} value={k}>
                {v.label}
              </option>
            ))}
          </select>
          <button
            onClick={() => setDesc((d) => !d)}
            className="flex items-center gap-1 rounded-md border border-line px-2 py-1 hover:bg-panel-2"
            title={desc ? 'Descending' : 'Ascending'}
          >
            {desc ? <ArrowDownWideNarrow size={13} /> : <ArrowUpNarrowWide size={13} />}
            {desc ? SORTS[sortKey].descLabel : SORTS[sortKey].ascLabel}
          </button>
        </div>
        <Segmented
          label="Status"
          value={statusF}
          onChange={setStatusF}
          options={[
            ['all', 'All'],
            ['triggered', `Triggered (${counts.triggered})`],
            ['pending', `Pending (${counts.pending})`],
          ]}
        />
        <Segmented
          label="Side"
          value={sideF}
          onChange={setSideF}
          options={[
            ['all', 'All'],
            ['long', 'Bullish (CE)'],
            ['short', 'Bearish (PE)'],
          ]}
        />
        <Segmented
          label="Confidence"
          value={confF}
          onChange={setConfF}
          options={[
            ['all', 'All'],
            ['High', `High (${counts.High})`],
            ['Medium', `Medium (${counts.Medium})`],
            ['Low', `Low (${counts.Low})`],
          ]}
        />
        <label className="flex items-center gap-1.5">
          <input type="checkbox" checked={hideBlocked} onChange={(e) => setHideBlocked(e.target.checked)} />
          <span>Hide blocked</span>
        </label>
      </div>

      {q.isLoading && <Empty>Loading…</Empty>}
      {q.isError && <Empty>Can't reach the backend. Start it with run_app.bat.</Empty>}
      {q.data && rows.length === 0 && <EmptyState status={status.data} scanning={scan.isPending} filtered={all.length > 0} />}

      <div className="grid gap-4 sm:grid-cols-2 xl:grid-cols-3">
        {rows.map((r) => (
          <SignalCard key={r.id} row={r} onClick={() => setSelected(r)} />
        ))}
      </div>
      </>
      )}

      {selected && <SignalDetail row={selected} onClose={() => setSelected(null)} />}
    </div>
  )
}

function SideBadge({ row }: { row: SignalRow }) {
  const long = row.signal.direction === 1
  return (
    <Badge tone={long ? 'up' : 'down'}>
      {long ? <ArrowUpRight size={12} /> : <ArrowDownRight size={12} />}
      &nbsp;{row.option ? `BUY ${row.option.option_type}` : long ? 'LONG' : 'SHORT'}
    </Badge>
  )
}

export function SignalCard({ row, onClick }: { row: SignalRow; onClick: () => void }) {
  const { signal: s, option: o, confidence: c } = row
  const dimmed = row.blocked || (row.risk && !row.risk.allowed)
  return (
    <Card onClick={onClick} className={clsx('space-y-4 p-4', dimmed && 'opacity-60')}>
      <div className="flex items-start justify-between gap-2">
        <div>
          <div className="flex items-center gap-2">
            <span className="text-lg font-semibold">{s.symbol}</span>
            <SideBadge row={row} />
          </div>
          <div className="num mt-0.5 text-sm text-muted">
            {o ? `${fmt.n(o.strike, 0)} ${o.option_type} · ${fmt.date(o.expiry)} expiry` : 'No F&O: stock levels only'}
          </div>
        </div>
        <div className="flex flex-col items-end gap-1">
          <Badge tone="accent">{s.style}</Badge>
          <Badge tone={row.status === 'triggered' ? 'warn' : 'muted'}>{row.status}</Badge>
        </div>
      </div>

      <ConfidenceMeter percent={c.percent} grade={c.grade} />

      <div className="grid grid-cols-4 gap-2 rounded-lg bg-panel-2 p-3">
        <Stat label="Entry" value={fmt.n(s.entry)} />
        <Stat label="Stop" value={fmt.n(s.stop)} tone="down" />
        <Stat label="T1" value={fmt.n(s.target1)} tone="up" />
        <Stat label="T2" value={fmt.n(s.target2)} tone="up" />
        {o && (
          <>
            <Stat label="Prem" value={fmt.n(o.premium_entry)} />
            <Stat label="Prem SL" value={fmt.n(o.premium_stop)} tone="down" />
            <Stat label="Prem T1" value={fmt.n(o.premium_t1)} tone="up" />
            <Stat label="Prem T2" value={fmt.n(o.premium_t2)} tone="up" />
          </>
        )}
      </div>

      <div className="flex items-center justify-between text-xs text-muted">
        <span>{fmt.label(s.strategy)}</span>
        <span className="num">
          exp {fmt.r(c.expectancy_r)} · n={c.symbol_trades}
        </span>
      </div>
      {row.confluence.length > 0 && <div className="text-xs text-accent">+ also: {row.confluence.map(fmt.label).join(', ')}</div>}
      <CheckSummary checks={row.checks} risk={row.risk} />
    </Card>
  )
}

export function SignalDetail({ row, onClose }: { row: SignalRow; onClose: () => void }) {
  const { signal: s, option: o, confidence: c } = row
  const [interval, setInterval] = useState(s.style === 'intraday' ? '5m' : '1d')
  const chart = useQuery({ queryKey: ['chart', s.symbol, interval], queryFn: () => api.chart(s.symbol, interval) })
  const levels: Level[] = useMemo(
    () => [
      { price: s.entry, label: 'Entry', color: '#6d8cff' },
      { price: s.stop, label: 'SL', color: '#ef4444' },
      { price: s.target1, label: 'T1', color: '#22c55e', dashed: true },
      { price: s.target2, label: 'T2', color: '#22c55e' },
    ],
    [s],
  )

  return (
    <div className="fixed inset-0 z-20 flex justify-end bg-black/50" onClick={onClose}>
      <div className="h-full w-full max-w-3xl overflow-y-auto border-l border-line bg-bg p-5" onClick={(e) => e.stopPropagation()}>
        <div className="mb-4 flex items-start justify-between">
          <div>
            <div className="flex items-center gap-2">
              <h2 className="text-xl font-semibold">{s.symbol}</h2>
              <SideBadge row={row} />
              <Badge tone="accent">{s.style}</Badge>
            </div>
            <div className="mt-1 text-sm text-muted">
              {fmt.label(s.strategy)}: {row.strategy_description}
            </div>
          </div>
          <button onClick={onClose} className="rounded-lg p-1 text-muted hover:bg-panel-2">
            <X size={18} />
          </button>
        </div>

        {(row.checks?.length || row.risk) && (
          <Card className="mb-4 p-3">
            <CheckList checks={row.checks} risk={row.risk} />
          </Card>
        )}

        <PaperTradeForm row={row} />

        <Card className="mb-4 p-3">
          <div className="mb-2 flex gap-1 text-xs">
            {['5m', '15m', '1d'].map((i) => (
              <button
                key={i}
                onClick={() => setInterval(i)}
                className={clsx('rounded px-2 py-0.5', interval === i ? 'bg-panel-2 text-text' : 'text-muted')}
              >
                {i}
              </button>
            ))}
          </div>
          {chart.data ? <PriceChart data={chart.data} levels={levels} /> : <div className="h-[380px]" />}
        </Card>

        <div className="grid gap-4 md:grid-cols-2">
          {!o ? (
            <Card className="space-y-2 p-4">
              <h3 className="text-sm font-semibold">Option trade</h3>
              <p className="text-sm text-muted">
                {s.symbol} has no options on NSE, so there is no option contract to suggest. The entry, stop and targets
                on the chart apply to the stock itself.
              </p>
            </Card>
          ) : (
          <Card className="space-y-3 p-4">
            <h3 className="text-sm font-semibold">Option trade</h3>
            <div className="num text-lg">
              {s.symbol} {fmt.n(o.strike, 0)} {o.option_type}{' '}
              <span className="text-sm text-muted">· {o.expiry} ({o.days_to_expiry}d)</span>
            </div>
            <div className="grid grid-cols-4 gap-2">
              <Stat label="Entry" value={fmt.n(o.premium_entry)} />
              <Stat label="SL" value={fmt.n(o.premium_stop)} tone="down" />
              <Stat label="T1" value={fmt.n(o.premium_t1)} tone="up" />
              <Stat label="T2" value={fmt.n(o.premium_t2)} tone="up" />
            </div>
            <div className="grid grid-cols-4 gap-2">
              <Stat label="Lots" value={o.lots ?? '–'} hint={`lot size ${o.lot_size || 'unknown'}`} />
              <Stat label="Capital" value={fmt.inr(o.capital_required)} />
              <Stat label="Max loss" value={fmt.inr(o.max_loss)} tone="down" />
              <Stat label="IV" value={fmt.pct(o.iv, 1)} hint={o.iv_source} />
            </div>
            <div className="grid grid-cols-4 gap-2">
              <Stat label="Delta" value={fmt.n(o.delta, 2)} />
              <Stat label="Theta/day" value={fmt.n(o.theta_per_day)} tone="down" />
              <Stat label="Spot" value={fmt.n(row.spot)} />
              <Stat label="Entry type" value={s.entry_type === 'stop' ? 'on break' : 'market'} />
            </div>
            <StructureInfo o={o} />
            {o.payoff && <PayoffPanel set={o.payoff} preferSpread={o.structure === 'debit_spread'} />}
            {o.notes.map((n) => (
              <div key={n} className="flex gap-2 text-xs text-warn">
                <AlertTriangle size={14} className="shrink-0" /> {n}
              </div>
            ))}
          </Card>
          )}

          <Card className="space-y-3 p-4">
            <h3 className="text-sm font-semibold">Why, and how reliable</h3>
            <ConfidenceMeter percent={c.percent} grade={c.grade} />
            <ul className="space-y-1 text-sm">
              {s.reasons.map((r) => (
                <li key={r} className="flex gap-2">
                  <span className="text-accent">•</span> {r}
                </li>
              ))}
            </ul>
            <div className="grid grid-cols-3 gap-2 rounded-lg bg-panel-2 p-3">
              <Stat label="Expectancy" value={fmt.r(c.expectancy_r)} tone={c.expectancy_r >= 0 ? 'up' : 'down'} />
              <Stat label="Symbol trades" value={c.symbol_trades} />
              <Stat label="Regime trades" value={c.regime_trades} />
              <Stat label="All-symbol trades" value={c.strategy_trades} />
              <Stat label="Regime raw win" value={fmt.pct(c.raw_regime_win_rate)} />
              <Stat label="Regime" value={s.regime.replace('|', ' · ')} />
            </div>
            <p className="text-xs text-muted">
              Confidence is the backtested win probability for this setup on {s.symbol} in the current regime. Small samples
              are pulled toward the strategy-wide rate. Underlying levels: entry {fmt.n(s.entry)}, SL {fmt.n(s.stop)}, T1{' '}
              {fmt.n(s.target1)}, T2 {fmt.n(s.target2)}. Half exits at T1 and the stop moves to cost.
              {s.entry_type === 'stop' && ` The trigger is valid for ${s.valid_bars} bars.`}
            </p>
          </Card>
        </div>
      </div>
    </div>
  )
}

function EmptyState({ status, scanning, filtered }: { status?: Status; scanning: boolean; filtered: boolean }) {
  if (scanning || status?.scanning || status?.backtesting)
    return <Empty>{status?.backtesting ? 'Refreshing backtests, then scanning…' : 'Scanning your watchlist…'}</Empty>
  if (status?.error)
    return (
      <Empty>
        <span className="text-down">Last scan failed: {status.error}</span>
        <br />
        If this is a broker login problem, switch the data source to Yahoo in Settings to keep getting suggestions.
      </Empty>
    )
  if (filtered) return <Empty>No suggestions of this type. Switch the filter to "all" to see the others.</Empty>
  if (!status?.scanned_at) return <Empty>No scan yet. Click "Scan now".</Empty>
  return (
    <Empty>
      No setups on the latest closed candles (scanned {fmt.time(status.scanned_at)}).
      {status.market_open
        ? ' The scanner re-checks every 5 minutes.'
        : ' Market is closed: positional setups use the last daily close; intraday setups appear from 09:20 on trading days.'}
    </Empty>
  )
}

export function PaperTradeForm({ row }: { row: SignalRow }) {
  const qc = useQueryClient()
  const track = useMutation({
    mutationFn: () => api.track(row),
    onSuccess: () => qc.invalidateQueries({ queryKey: ['journal'] }),
  })
  const o = row.option
  const [lots, setLots] = useState(String(Math.max(1, o?.lots || 1)))
  const [qty, setQty] = useState('1')
  const [price, setPrice] = useState(String(o ? o.premium_entry : Number(row.spot.toFixed(2))))
  const open = useMutation({
    mutationFn: () =>
      api.paperOpen({
        row,
        entry_price: Number(price),
        ...(o ? { lots: Number(lots) } : { qty: Number(qty) }),
      }),
    onSuccess: () => qc.invalidateQueries({ queryKey: ['paper'] }),
  })
  const units = o ? Number(lots) * (o.lot_size || 1) : Number(qty)
  const cost = units * Number(price)
  const valid = Number(price) > 0 && units > 0

  return (
    <Card className="mb-4 space-y-2 border-accent/40 p-3">
      <div className="flex flex-wrap items-end gap-3">
        <div className="text-sm font-semibold">Virtual (paper) trade <span className="font-normal text-xs text-muted">· no real order is placed</span></div>
        {o ? (
          <label className="text-xs text-muted">
            Lots <span className="text-[10px]">(×{o.lot_size || 1})</span>
            <input value={lots} onChange={(e) => setLots(e.target.value.replace(/\D/g, ''))} className={smallInput} />
          </label>
        ) : (
          <label className="text-xs text-muted">
            Quantity
            <input value={qty} onChange={(e) => setQty(e.target.value.replace(/\D/g, ''))} className={smallInput} />
          </label>
        )}
        <label className="text-xs text-muted">
          {o ? `Entry premium (${o.option_type} ${fmt.n(o.strike, 0)})` : 'Entry price'}
          <input value={price} onChange={(e) => setPrice(e.target.value.replace(/[^\d.]/g, ''))} className={smallInput} />
        </label>
        <div className="text-xs text-muted">
          Cost <span className="num text-text">{fmt.inr(cost)}</span>
        </div>
        <div className="ml-auto flex items-center gap-2">
          {track.isSuccess ? (
            <Link to="/journal" className="text-xs text-accent underline">
              Tracking ✓ view journal
            </Link>
          ) : (
            <Button variant="ghost" onClick={() => track.mutate()} disabled={track.isPending}>
              {track.isPending ? 'Adding…' : 'Track in journal'}
            </Button>
          )}
          {open.isSuccess ? (
            <Link to="/paper" className="text-xs text-up underline">
              Logged ✓ view paper trades
            </Link>
          ) : (
            <Button onClick={() => open.mutate()} disabled={!valid || open.isPending}>
              {open.isPending ? 'Logging…' : `Virtual buy ${o ? o.option_type : row.signal.direction === 1 ? 'stock' : '(short) stock'}`}
            </Button>
          )}
        </div>
      </div>
      {o && (
        <div className="text-[11px] text-muted">
          Default premium is the model estimate. If you can see the real quote, enter it for a realistic paper P&L.
        </div>
      )}
      {open.isError && <div className="text-xs text-down">{(open.error as Error).message}</div>}
    </Card>
  )
}

const smallInput = 'num mt-0.5 block w-28 rounded-md border border-line bg-panel-2 px-2 py-1 text-sm text-text outline-none focus:border-accent'
