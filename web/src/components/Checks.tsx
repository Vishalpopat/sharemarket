import clsx from 'clsx'
import { AlertTriangle, Ban, CheckCircle2, Info, ShieldAlert } from 'lucide-react'
import { fmt, type Check, type OptionTrade, type Portfolio, type RiskCheck } from '../api'

const LEVEL = {
  block: { icon: Ban, cls: 'text-down', label: 'Skip' },
  warn: { icon: AlertTriangle, cls: 'text-warn', label: 'Caution' },
  info: { icon: Info, cls: 'text-accent', label: 'Note' },
} as const

/** One-line status for a card: blocked reason first, else the most important warning. */
export function CheckSummary({ checks = [], risk }: { checks?: Check[]; risk?: RiskCheck }) {
  const block = checks.find((c) => c.level === 'block')
  if (risk && !risk.allowed) {
    return (
      <div className="flex items-start gap-1.5 rounded-md bg-down/10 px-2 py-1 text-[11px] text-down">
        <ShieldAlert size={13} className="mt-px shrink-0" /> Risk limit: {risk.reasons[0]}
      </div>
    )
  }
  if (block) {
    return (
      <div className="flex items-start gap-1.5 rounded-md bg-down/10 px-2 py-1 text-[11px] text-down">
        <Ban size={13} className="mt-px shrink-0" /> {block.message}
      </div>
    )
  }
  const warn = checks.find((c) => c.level === 'warn')
  if (warn) {
    return (
      <div className="flex items-start gap-1.5 rounded-md bg-warn/10 px-2 py-1 text-[11px] text-warn">
        <AlertTriangle size={13} className="mt-px shrink-0" /> {warn.message}
      </div>
    )
  }
  const info = checks.find((c) => c.level === 'info' && c.type === 'replay') ?? checks.find((c) => c.level === 'info' && c.type === 'regime')
  return info ? (
    <div className="flex items-start gap-1.5 rounded-md bg-up/10 px-2 py-1 text-[11px] text-up">
      <CheckCircle2 size={13} className="mt-px shrink-0" /> {info.message}
    </div>
  ) : null
}

/** Full list for the detail panel. */
export function CheckList({ checks = [], risk }: { checks?: Check[]; risk?: RiskCheck }) {
  if (!checks.length && !risk) return null
  return (
    <div className="space-y-1.5">
      {risk && (
        <div className={clsx('flex items-start gap-2 text-xs', risk.allowed ? 'text-up' : 'text-down')}>
          {risk.allowed ? <CheckCircle2 size={14} className="shrink-0" /> : <ShieldAlert size={14} className="shrink-0" />}
          <span>
            {risk.allowed
              ? `Within your portfolio risk limits (sector: ${risk.sector}, trade risk ${fmt.inr(risk.trade_risk)})`
              : `Blocked by risk limits: ${risk.reasons.join('; ')}`}
          </span>
        </div>
      )}
      {checks.map((c, i) => {
        const L = LEVEL[c.level]
        return (
          <div key={i} className={clsx('flex items-start gap-2 text-xs', L.cls)}>
            <L.icon size={14} className="shrink-0" />
            <span>
              <b>{L.label}:</b> {c.message}
            </span>
          </div>
        )
      })}
    </div>
  )
}

/** IV rank, spread alternative and liquidity for an option suggestion. */
export function StructureInfo({ o }: { o: OptionTrade }) {
  return (
    <div className="space-y-1.5 rounded-lg bg-panel-2 p-3 text-xs">
      <div>
        <b>IV rank:</b> {o.iv_rank == null ? 'unknown' : fmt.pct(o.iv_rank)} ·{' '}
        <span className={o.structure === 'debit_spread' ? 'text-warn' : 'text-text'}>
          {o.structure === 'debit_spread' ? 'Suggested: debit spread' : 'Suggested: single option'}
        </span>
      </div>
      {o.structure_reason && <div className="text-muted">{o.structure_reason}</div>}
      {o.spread && (
        <div className="num">
          Spread: buy {o.spread.buy_strike} / sell {o.spread.sell_strike} {o.option_type} for ~{fmt.n(o.spread.debit)} (max profit{' '}
          {fmt.n(o.spread.max_profit)}
          {o.spread.cost_saving_pct != null ? `, ${fmt.pct(o.spread.cost_saving_pct)} cheaper than the single option` : ''})
        </div>
      )}
      {o.liquidity && (
        <div className={clsx(o.liquidity.checked && !o.liquidity.liquid ? 'text-warn' : 'text-muted')}>
          <b>Liquidity:</b>{' '}
          {!o.liquidity.checked
            ? o.liquidity.note
            : o.liquidity.liquid
              ? `OK (OI ${fmt.n(o.liquidity.oi, 0)}, volume ${fmt.n(o.liquidity.volume, 0)} on ${o.liquidity.as_of})`
              : o.liquidity.note}
        </div>
      )}
    </div>
  )
}

export function PortfolioBar({ p }: { p: Portfolio }) {
  const s = p.state
  const l = p.limits
  const riskPct = s.open_risk_pct ?? 0
  const over = riskPct >= l.max_total_risk_pct || s.open_positions >= l.max_open_positions
  const lossHit = (s.pnl_today_pct ?? 0) <= -l.daily_loss_limit_pct
  return (
    <div
      className={clsx(
        'flex flex-wrap items-center gap-x-5 gap-y-1 rounded-lg border px-3 py-2 text-xs',
        over || lossHit ? 'border-down/40 bg-down/5' : 'border-line bg-panel',
      )}
    >
      <span className="font-medium">Portfolio (paper)</span>
      <span>
        Positions <b className="num">{s.open_positions}</b>/{l.max_open_positions}
      </span>
      <span className={riskPct >= l.max_total_risk_pct ? 'text-down' : ''}>
        Open risk <b className="num">{fmt.pct(riskPct, 1)}</b> of capital (limit {fmt.pct(l.max_total_risk_pct)})
      </span>
      <span>
        New today <b className="num">{s.new_today}</b>/{l.max_new_per_day}
      </span>
      <span className={(s.pnl_today_pct ?? 0) < 0 ? 'text-down' : 'text-up'}>
        P&L today <b className="num">{fmt.inr(s.pnl_today)}</b>
      </span>
      {p.real?.available && p.real.positions > 0 && (
        <span className="text-muted" title="Change in Settings > Portfolio risk limits">
          {p.real.counted
            ? `incl. ${p.real.positions} real mStock position${p.real.positions > 1 ? 's' : ''}`
            : `${p.real.positions} real mStock position${p.real.positions > 1 ? 's' : ''} not counted`}
        </span>
      )}
      {(over || lossHit) && (
        <span className="text-down">
          {lossHit ? 'Daily loss limit reached: new trades blocked' : 'Limit reached: new suggestions are blocked'}
        </span>
      )}
    </div>
  )
}
