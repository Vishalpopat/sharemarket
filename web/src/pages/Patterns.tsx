import { useState } from 'react'
import { Link } from 'react-router-dom'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import clsx from 'clsx'
import { Play } from 'lucide-react'
import { api, fmt, type Pattern } from '../api'
import { Badge, Button, Card, Empty, Stat } from '../components/ui'

type StatusF = 'validated' | 'validated,promising' | 'all'
const STATUS_TONE: Record<Pattern['status'], 'up' | 'accent' | 'muted' | 'down'> = {
  validated: 'up',
  promising: 'accent',
  'insufficient data': 'muted',
  rejected: 'down',
}

export function PatternsPanel() {
  const qc = useQueryClient()
  const [status, setStatus] = useState<StatusF>('validated,promising')
  const [direction, setDirection] = useState<'all' | '1' | '-1'>('all')
  const [group, setGroup] = useState<'all' | 'indices' | 'fno_stocks'>('all')
  const [profile, setProfile] = useState('all')
  const [minWin, setMinWin] = useState(60)
  const [minN, setMinN] = useState(20)
  const [firing, setFiring] = useState(false)
  const [sort, setSort] = useState<'win' | 'lift' | 'avg_r' | 'n'>('win')

  const q = useQuery({
    queryKey: ['patterns', status, direction, group, profile, minWin, minN, firing],
    queryFn: () =>
      api.patterns({
        status: status === 'all' ? undefined : status,
        direction: direction === 'all' ? undefined : direction,
        group,
        profile,
        min_win: minWin / 100,
        min_n: minN,
        firing,
      }),
    refetchInterval: (query) => (query.state.data?.run.running ? 5000 : false),
  })
  const run = useMutation({
    mutationFn: api.runPatterns,
    onSuccess: () => setTimeout(() => qc.invalidateQueries({ queryKey: ['patterns'] }), 2000),
  })

  const data = q.data
  const rules = [...(data?.rules ?? [])].sort((a, b) => {
    const v = (p: Pattern) =>
      sort === 'win'
        ? p.validation.win_rate ?? 0
        : sort === 'lift'
          ? (p.validation.win_rate ?? 0) - p.base_val
          : sort === 'avg_r'
            ? p.validation.avg_r ?? -9
            : p.validation.n
    return v(b) - v(a)
  })

  return (
    <div className="space-y-4">
      <Card className="space-y-2 p-4">
        <div className="flex flex-wrap items-start gap-3">
          <div className="max-w-3xl text-sm">
            <div className="font-semibold">Discovered patterns</div>
            <p className="text-xs text-muted">
              Tens of thousands of condition combinations (trend, moving-average touches, RSI, candles, day of week, days to expiry,
              VIX, option-chain data) mined on the <b>earlier</b> part of history, then re-tested on <b>later data the search never
              saw</b>. <Badge tone="up">validated</Badge> passed a significance test corrected for the number of rules tried;
              {' '}<Badge tone="accent">promising</Badge> beat the base rate on unseen data but the sample is still small. Trades
              enter at the next day's open.
            </p>
          </div>
          <div className="ml-auto">
            <Button onClick={() => run.mutate()} disabled={run.isPending || data?.run.running}>
              <Play size={14} /> {data?.run.running ? 'Discovering…' : 'Re-run discovery'}
            </Button>
          </div>
        </div>
        {data?.meta && (
          <div className="grid grid-cols-2 gap-3 sm:grid-cols-6">
            {Object.entries(data.meta.groups).map(([g, m]) => (
              <Stat
                key={g}
                label={g === 'indices' ? 'Indices' : 'F&O stocks'}
                value={`${m.symbols} sym · ${(m.rows / 1000).toFixed(0)}k days`}
                hint={`${m.from} to ${m.to}; unseen-test period from ${m.split_date}`}
              />
            ))}
            <Stat label="Validated" value={data.meta.counts.validated} tone="up" />
            <Stat label="Promising" value={data.meta.counts.promising} />
            <Stat label="Rejected on unseen data" value={data.meta.counts.rejected} tone="down" />
            <Stat label="Generated" value={fmt.time(data.meta.generated_at)} />
          </div>
        )}
        {data?.run.error && <div className="text-xs text-down">Last run failed: {data.run.error}</div>}
      </Card>

      <div className="flex flex-wrap items-center gap-x-4 gap-y-2 text-xs">
        <Seg label="Status" value={status} onChange={setStatus} options={[['validated', 'Validated'], ['validated,promising', '+ Promising'], ['all', 'All']]} />
        <Seg label="Side" value={direction} onChange={setDirection} options={[['all', 'All'], ['1', 'Bullish (CE)'], ['-1', 'Bearish (PE)']]} />
        <Seg label="Group" value={group} onChange={setGroup} options={[['all', 'All'], ['indices', 'Indices'], ['fno_stocks', 'F&O stocks']]} />
        <label className="flex items-center gap-1.5">
          <span className="text-muted">Trade profile</span>
          <select value={profile} onChange={(e) => setProfile(e.target.value)} className={selectCls}>
            <option value="all">All</option>
            {Object.entries(data?.profiles ?? {}).map(([k, p]) => (
              <option key={k} value={k}>
                {p.label}
              </option>
            ))}
          </select>
        </label>
        <label className="flex items-center gap-1.5">
          <span className="text-muted">Min win rate (unseen) %</span>
          <input type="number" value={minWin} onChange={(e) => setMinWin(Number(e.target.value))} className={clsx(selectCls, 'w-16')} />
        </label>
        <label className="flex items-center gap-1.5">
          <span className="text-muted">Min trades (unseen)</span>
          <input type="number" value={minN} onChange={(e) => setMinN(Number(e.target.value))} className={clsx(selectCls, 'w-16')} />
        </label>
        <label className="flex items-center gap-1.5">
          <input type="checkbox" checked={firing} onChange={(e) => setFiring(e.target.checked)} />
          <span>Only patterns matching today</span>
        </label>
        <label className="ml-auto flex items-center gap-1.5">
          <span className="text-muted">Sort</span>
          <select value={sort} onChange={(e) => setSort(e.target.value as typeof sort)} className={selectCls}>
            <option value="win">Win rate (unseen data)</option>
            <option value="lift">Lift over base rate</option>
            <option value="avg_r">Avg R (unseen data)</option>
            <option value="n">Most trades</option>
          </select>
        </label>
      </div>

      {q.isLoading && <Empty>Loading…</Empty>}
      {data && !data.meta && (
        <Empty>No discovery run yet. Click "Re-run discovery" (takes a few minutes).</Empty>
      )}
      {data?.meta && rules.length === 0 && <Empty>No patterns match these filters. Try lowering the minimum win rate or trades.</Empty>}

      <div className="grid gap-3 lg:grid-cols-2">
        {rules.map((r) => (
          <PatternCard key={r.id} p={r} />
        ))}
      </div>
    </div>
  )
}

function PatternCard({ p }: { p: Pattern }) {
  const v = p.validation
  const d = p.discovery
  const lift = (v.win_rate ?? 0) - p.base_val
  const years = Object.entries(p.by_year)
  return (
    <Card className="space-y-3 p-4">
      <div className="flex flex-wrap items-center gap-2">
        <Badge tone={p.direction === 1 ? 'up' : 'down'}>{p.side}</Badge>
        <Badge tone={STATUS_TONE[p.status]}>{p.status}</Badge>
        <Badge>{p.group === 'indices' ? 'indices' : 'F&O stocks'}</Badge>
        {p.uses_option_chain && <Badge tone="warn">option chain</Badge>}
      </div>
      <div className="text-sm font-medium leading-snug">{p.description}</div>
      <div className="text-xs text-muted">Trade: buy next open, {p.profile_label}</div>

      <div className="grid grid-cols-2 gap-3 rounded-lg bg-panel-2 p-3">
        <div>
          <div className="mb-1 text-[11px] uppercase tracking-wide text-muted">Unseen data (validation)</div>
          <div className="flex items-baseline gap-2">
            <span className={clsx('num text-2xl font-semibold', lift > 0 ? 'text-up' : 'text-down')}>{fmt.pct(v.win_rate)}</span>
            <span className="num text-xs text-muted">
              of {v.n} · base {fmt.pct(p.base_val)}
            </span>
          </div>
          <div className="num text-xs">
            avg <span className={(v.avg_r ?? 0) >= 0 ? 'text-up' : 'text-down'}>{fmt.r(v.avg_r)}</span> · {v.symbols} symbols
          </div>
        </div>
        <div>
          <div className="mb-1 text-[11px] uppercase tracking-wide text-muted">Discovery period</div>
          <div className="flex items-baseline gap-2">
            <span className="num text-2xl font-semibold text-muted">{fmt.pct(d.win_rate)}</span>
            <span className="num text-xs text-muted">
              of {d.n} · base {fmt.pct(p.base_disc)}
            </span>
          </div>
          <div className="num text-xs text-muted">
            avg {fmt.r(d.avg_r)} · p(adj) {p.p_adjusted == null ? '–' : p.p_adjusted < 0.001 ? '<0.001' : p.p_adjusted.toFixed(3)}
          </div>
        </div>
      </div>

      {years.length > 0 && (
        <div className="flex flex-wrap gap-1">
          {years.map(([y, s]) => (
            <span
              key={y}
              title={`${s.n} trades`}
              className={clsx(
                'num rounded px-1.5 py-0.5 text-[10px]',
                s.win_rate >= p.base_val ? 'bg-up/15 text-up' : 'bg-down/15 text-down',
              )}
            >
              {y}: {Math.round(s.win_rate * 100)}% ({s.n})
            </span>
          ))}
        </div>
      )}

      <div className="text-xs">
        {p.firing_now.length > 0 ? (
          <span>
            <span className="font-medium text-accent">Matching now: </span>
            {p.firing_now.slice(0, 12).map((s, i) => (
              <span key={s}>
                {i > 0 && ', '}
                <Link to={`/analyze/${encodeURIComponent(s)}`} className="underline hover:text-accent">
                  {s}
                </Link>
              </span>
            ))}
            {p.firing_now.length > 12 && ` +${p.firing_now.length - 12} more`}
          </span>
        ) : (
          <span className="text-muted">
            Not matching today. Last seen: {p.recent.slice(0, 3).map((r) => `${r.symbol} ${r.date}`).join(', ') || '–'}
          </span>
        )}
      </div>
    </Card>
  )
}

const selectCls = 'rounded-md border border-line bg-panel-2 px-2 py-1 text-text outline-none focus:border-accent'

function Seg<T extends string>({ label, value, onChange, options }: { label: string; value: T; onChange: (v: T) => void; options: [T, string][] }) {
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
