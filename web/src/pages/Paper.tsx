import { useState } from 'react'
import { Link } from 'react-router-dom'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import clsx from 'clsx'
import { Trash2 } from 'lucide-react'
import { api, fmt, type PaperTrade } from '../api'
import { Badge, Button, Card, Empty, Stat } from '../components/ui'

export default function PaperPage() {
  const q = useQuery({ queryKey: ['paper'], queryFn: api.paper, refetchInterval: 30000 })
  const [tab, setTab] = useState<'open' | 'closed'>('open')

  if (q.isLoading) return <Empty>Loading…</Empty>
  if (q.isError || !q.data) return <Empty>Couldn't load paper trades.</Empty>
  const { summary: s, open, closed } = q.data

  return (
    <div className="space-y-5">
      <div className="flex flex-wrap items-baseline gap-3">
        <h1 className="text-xl font-semibold">Paper trades</h1>
        <span className="text-sm text-muted">Virtual positions from suggestions. Prices refresh every 30 seconds.</span>
      </div>

      <Card className="grid grid-cols-2 gap-4 p-4 sm:grid-cols-4 lg:grid-cols-8">
        <Stat label="Open positions" value={s.open_positions} />
        <Stat label="Invested" value={fmt.inr(s.invested)} />
        <Stat label="Current value" value={fmt.inr(s.current_value)} />
        <Stat label="Unrealised P&L" value={fmt.inr(s.unrealized_pnl)} tone={s.unrealized_pnl >= 0 ? 'up' : 'down'} />
        <Stat label="Realised P&L" value={fmt.inr(s.realized_pnl)} tone={s.realized_pnl >= 0 ? 'up' : 'down'} />
        <Stat label="Total P&L" value={fmt.inr(s.total_pnl)} tone={s.total_pnl >= 0 ? 'up' : 'down'} />
        <Stat label="Win rate (closed)" value={s.win_rate == null ? '–' : `${fmt.pct(s.win_rate)} of ${s.closed_trades}`} />
        <Stat label="Avg win / loss" value={`${fmt.inr(s.avg_win)} / ${fmt.inr(s.avg_loss)}`} />
      </Card>

      <div className="flex rounded-lg border border-line p-0.5 text-sm w-fit">
        {(['open', 'closed'] as const).map((t) => (
          <button
            key={t}
            onClick={() => setTab(t)}
            className={clsx('rounded-md px-3 py-1 capitalize', tab === t ? 'bg-panel-2 text-text' : 'text-muted')}
          >
            {t} ({t === 'open' ? open.length : closed.length})
          </button>
        ))}
      </div>

      {tab === 'open' &&
        (open.length === 0 ? (
          <Empty>
            No open paper trades. Open a suggestion on the <Link to="/" className="text-accent underline">Signals</Link> page and
            click "Virtual buy".
          </Empty>
        ) : (
          <Card className="overflow-x-auto">
            <table className="w-full min-w-[1100px] text-sm">
              <thead className="text-left text-xs uppercase text-muted">
                <tr className="border-b border-line">
                  <th className="px-3 py-2">Position</th>
                  <th className="px-3 py-2 text-right">Qty</th>
                  <th className="px-3 py-2 text-right">Buy price</th>
                  <th className="px-3 py-2 text-right">Current</th>
                  <th className="px-3 py-2 text-right">Buy value</th>
                  <th className="px-3 py-2 text-right">Current value</th>
                  <th className="px-3 py-2 text-right">P&L</th>
                  <th className="px-3 py-2">Underlying vs plan</th>
                  <th className="px-3 py-2 text-right">Held / expiry</th>
                  <th className="px-3 py-2" />
                </tr>
              </thead>
              <tbody>
                {open.map((t) => (
                  <OpenRow key={t.id} t={t} />
                ))}
              </tbody>
            </table>
          </Card>
        ))}

      {tab === 'closed' &&
        (closed.length === 0 ? (
          <Empty>No closed paper trades yet.</Empty>
        ) : (
          <Card className="overflow-x-auto">
            <table className="w-full min-w-[900px] text-sm">
              <thead className="text-left text-xs uppercase text-muted">
                <tr className="border-b border-line">
                  <th className="px-3 py-2">Position</th>
                  <th className="px-3 py-2 text-right">Qty</th>
                  <th className="px-3 py-2 text-right">Buy</th>
                  <th className="px-3 py-2 text-right">Exit</th>
                  <th className="px-3 py-2 text-right">P&L</th>
                  <th className="px-3 py-2 text-right">Held</th>
                  <th className="px-3 py-2">Opened → closed</th>
                  <th className="px-3 py-2" />
                </tr>
              </thead>
              <tbody>
                {closed.map((t) => (
                  <tr key={t.id} className="border-b border-line/40">
                    <td className="px-3 py-2"><PositionCell t={t} /></td>
                    <td className="num px-3 py-2 text-right">{t.qty}</td>
                    <td className="num px-3 py-2 text-right">{fmt.n(t.entry_price)}</td>
                    <td className="num px-3 py-2 text-right">{fmt.n(t.exit_price)}</td>
                    <td className={clsx('num px-3 py-2 text-right', (t.pnl ?? 0) >= 0 ? 'text-up' : 'text-down')}>
                      {fmt.inr(t.pnl)} <span className="text-xs">({fmt.n(t.pnl_pct)}%)</span>
                    </td>
                    <td className="num px-3 py-2 text-right">{t.days_held}d</td>
                    <td className="px-3 py-2 text-xs text-muted">
                      {fmt.time(t.created_at)} → {fmt.time(t.exit_time)}
                    </td>
                    <td className="px-3 py-2"><DeleteButton t={t} /></td>
                  </tr>
                ))}
              </tbody>
            </table>
          </Card>
        ))}

      <p className="text-xs text-muted">
        Option prices marked <Badge tone="warn">model</Badge> are Black-Scholes estimates from the current underlying price, the IV at
        entry and the time left to expiry. They ignore IV changes, so check the real quote before acting. With mStock connected,
        live option prices replace them.
      </p>

      <RealAccount />
    </div>
  )
}

/** Read-only view of the real mStock account. Nothing here can place, change or close a position. */
function RealAccount() {
  const q = useQuery({ queryKey: ['broker-account'], queryFn: () => api.brokerAccount(), refetchInterval: 60000 })
  const qc = useQueryClient()
  const refresh = useMutation({
    mutationFn: () => api.brokerAccount(true),
    onSuccess: (d) => qc.setQueryData(['broker-account'], d),
  })
  const d = q.data
  const posPnl = (d?.positions ?? []).reduce((a, p) => a + (p.pnl ?? 0), 0)
  const holdPnl = (d?.holdings ?? []).reduce((a, h) => a + (h.pnl ?? 0), 0)
  return (
    <div className="space-y-3 border-t border-line pt-5">
      <div className="flex flex-wrap items-baseline gap-3">
        <h2 className="text-lg font-semibold">Real account (mStock)</h2>
        <span className="text-sm text-muted">Read-only view: this app never places, changes or closes real positions.</span>
        <span className="ml-auto" />
        <Button variant="ghost" onClick={() => refresh.mutate()} disabled={refresh.isPending}>
          {refresh.isPending ? 'Refreshing…' : 'Refresh'}
        </Button>
      </div>
      {q.isLoading && <Empty>Loading account…</Empty>}
      {d && !d.available && <Empty>Real account not available: {d.error ?? 'no broker connected'}</Empty>}
      {d?.available && (
        <>
          <Card className="overflow-x-auto">
            <div className="flex items-baseline gap-3 px-3 pt-3 text-sm">
              <span className="font-medium">Open F&O positions ({d.positions.length})</span>
              <span className={clsx('num', posPnl >= 0 ? 'text-up' : 'text-down')}>{fmt.inr(posPnl)}</span>
            </div>
            {d.positions.length === 0 ? (
              <div className="px-3 py-4 text-sm text-muted">No open positions.</div>
            ) : (
              <table className="w-full min-w-[800px] text-sm">
                <thead className="text-left text-xs uppercase text-muted">
                  <tr className="border-b border-line">
                    <th className="px-3 py-2">Contract</th>
                    <th className="px-3 py-2">Product</th>
                    <th className="px-3 py-2 text-right">Qty</th>
                    <th className="px-3 py-2 text-right">Avg price</th>
                    <th className="px-3 py-2 text-right">LTP</th>
                    <th className="px-3 py-2 text-right">P&L</th>
                  </tr>
                </thead>
                <tbody className="num">
                  {d.positions.map((p) => (
                    <tr key={p.name + p.product} className="border-b border-line/40">
                      <td className="px-3 py-2">
                        <Link to={`/analyze/${encodeURIComponent(p.symbol)}`} className="hover:text-accent">
                          {p.name}
                        </Link>
                      </td>
                      <td className="px-3 py-2 text-muted">{p.product ?? '–'}</td>
                      <td className={clsx('px-3 py-2 text-right', p.qty < 0 && 'text-down')}>{p.qty}</td>
                      <td className="px-3 py-2 text-right">{fmt.n(p.avg_price)}</td>
                      <td className="px-3 py-2 text-right">{fmt.n(p.ltp)}</td>
                      <td className={clsx('px-3 py-2 text-right', (p.pnl ?? 0) >= 0 ? 'text-up' : 'text-down')}>{fmt.inr(p.pnl)}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            )}
          </Card>
          <Card className="overflow-x-auto">
            <div className="flex items-baseline gap-3 px-3 pt-3 text-sm">
              <span className="font-medium">Holdings ({d.holdings.length})</span>
              <span className={clsx('num', holdPnl >= 0 ? 'text-up' : 'text-down')}>{fmt.inr(holdPnl)}</span>
            </div>
            {d.holdings.length === 0 ? (
              <div className="px-3 py-4 text-sm text-muted">No holdings.</div>
            ) : (
              <table className="w-full min-w-[700px] text-sm">
                <thead className="text-left text-xs uppercase text-muted">
                  <tr className="border-b border-line">
                    <th className="px-3 py-2">Stock</th>
                    <th className="px-3 py-2 text-right">Qty</th>
                    <th className="px-3 py-2 text-right">Avg price</th>
                    <th className="px-3 py-2 text-right">LTP</th>
                    <th className="px-3 py-2 text-right">P&L</th>
                  </tr>
                </thead>
                <tbody className="num">
                  {d.holdings.map((h) => (
                    <tr key={h.isin ?? h.name} className="border-b border-line/40">
                      <td className="px-3 py-2">{h.name}</td>
                      <td className="px-3 py-2 text-right">{h.qty}</td>
                      <td className="px-3 py-2 text-right">{fmt.n(h.avg_price)}</td>
                      <td className="px-3 py-2 text-right">{fmt.n(h.ltp)}</td>
                      <td className={clsx('px-3 py-2 text-right', (h.pnl ?? 0) >= 0 ? 'text-up' : 'text-down')}>{fmt.inr(h.pnl)}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            )}
          </Card>
          <p className="text-xs text-muted">Updated {fmt.time(d.fetched_at)} · refreshes every minute.</p>
        </>
      )}
    </div>
  )
}

function PositionCell({ t }: { t: PaperTrade }) {
  return (
    <div>
      <div className="flex items-center gap-2">
        <Link to={`/analyze/${encodeURIComponent(t.symbol)}`} className="font-medium hover:text-accent">
          {t.symbol}
        </Link>
        {t.instrument === 'OPTION' ? (
          <Badge tone={t.option_type === 'CE' ? 'up' : 'down'}>
            {fmt.n(t.strike, 0)} {t.option_type}
          </Badge>
        ) : (
          <Badge tone={t.direction === 1 ? 'up' : 'down'}>{t.direction === 1 ? 'LONG' : 'SHORT'} stock</Badge>
        )}
      </div>
      <div className="text-[11px] text-muted">
        {fmt.label(t.strategy)} · {t.style}
        {t.expiry ? ` · exp ${fmt.date(t.expiry)}` : ''}
      </div>
    </div>
  )
}

const LEVEL_TONE: Record<string, 'up' | 'down' | 'warn' | 'muted' | 'accent'> = {
  'T2 hit': 'up',
  'T1 hit': 'up',
  'SL hit': 'down',
  'Near SL': 'warn',
  Expired: 'down',
  'In trade': 'accent',
}

function OpenRow({ t }: { t: PaperTrade }) {
  const qc = useQueryClient()
  const [exitPrice, setExitPrice] = useState('')
  const [confirming, setConfirming] = useState(false)
  const exit = useMutation({
    mutationFn: () => api.paperExit(t.id, exitPrice ? Number(exitPrice) : undefined),
    onSuccess: () => qc.invalidateQueries({ queryKey: ['paper'] }),
  })
  const pnlTone = (t.pnl ?? 0) >= 0 ? 'text-up' : 'text-down'

  return (
    <tr className="border-b border-line/40 align-top">
      <td className="px-3 py-2"><PositionCell t={t} /></td>
      <td className="num px-3 py-2 text-right">
        {t.qty}
        {t.lots ? <div className="text-[11px] text-muted">{t.lots} lot{t.lots > 1 ? 's' : ''}</div> : null}
      </td>
      <td className="num px-3 py-2 text-right">{fmt.n(t.entry_price)}</td>
      <td className="num px-3 py-2 text-right">
        {fmt.n(t.current_price)}
        <div>
          <Badge tone={t.price_source === 'live' ? 'up' : 'warn'}>{t.price_source}</Badge>
        </div>
      </td>
      <td className="num px-3 py-2 text-right">{fmt.inr(t.buy_value)}</td>
      <td className="num px-3 py-2 text-right">{fmt.inr(t.current_value)}</td>
      <td className={clsx('num px-3 py-2 text-right', pnlTone)}>
        {fmt.inr(t.pnl)}
        <div className="text-xs">{t.pnl_pct == null ? '' : `${t.pnl_pct >= 0 ? '+' : ''}${fmt.n(t.pnl_pct)}%`}</div>
      </td>
      <td className="px-3 py-2 text-xs">
        <Badge tone={LEVEL_TONE[t.level_status] ?? 'muted'}>{t.level_status}</Badge>
        <div className="num mt-1 text-muted">
          spot {fmt.n(t.spot)} · {t.r_now == null ? '' : `${t.r_now >= 0 ? '+' : ''}${t.r_now}R`}
        </div>
        <div className="num text-muted">
          SL {fmt.n(t.stop)} · T1 {fmt.n(t.target1)} · T2 {fmt.n(t.target2)}
        </div>
        {t.instrument === 'OPTION' && (
          <div className="num text-muted">
            prem SL {fmt.n(t.prem_stop)} · T1 {fmt.n(t.prem_t1)} · T2 {fmt.n(t.prem_t2)}
          </div>
        )}
      </td>
      <td className="num px-3 py-2 text-right text-xs">
        {t.days_held}d held
        {t.days_to_expiry != null && (
          <div className={clsx(t.days_to_expiry < 2 ? 'text-warn' : 'text-muted')}>{t.days_to_expiry}d to expiry</div>
        )}
      </td>
      <td className="px-3 py-2">
        {!confirming ? (
          <Button variant="ghost" onClick={() => setConfirming(true)}>
            Exit
          </Button>
        ) : (
          <div className="flex w-40 flex-col gap-1">
            <input
              value={exitPrice}
              onChange={(e) => setExitPrice(e.target.value.replace(/[^\d.]/g, ''))}
              placeholder={`at ${fmt.n(t.current_price)}`}
              className="num rounded-md border border-line bg-panel-2 px-2 py-1 text-xs outline-none focus:border-accent"
            />
            <div className="flex gap-1">
              <Button onClick={() => exit.mutate()} disabled={exit.isPending}>
                Confirm
              </Button>
              <Button variant="ghost" onClick={() => setConfirming(false)}>
                Cancel
              </Button>
            </div>
            <span className="text-[10px] text-muted">Blank = current price</span>
            {exit.isError && <span className="text-[10px] text-down">{(exit.error as Error).message}</span>}
          </div>
        )}
      </td>
    </tr>
  )
}

function DeleteButton({ t }: { t: PaperTrade }) {
  const qc = useQueryClient()
  const del = useMutation({
    mutationFn: () => api.paperDelete(t.id),
    onSuccess: () => qc.invalidateQueries({ queryKey: ['paper'] }),
  })
  return (
    <button
      onClick={() => {
        if (confirm(`Delete paper trade ${t.symbol} #${t.id}? This removes it from the record.`)) del.mutate()
      }}
      className="text-muted hover:text-down"
      title="Delete from record"
    >
      <Trash2 size={14} />
    </button>
  )
}
