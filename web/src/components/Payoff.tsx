import { useMemo, useRef, useState } from 'react'
import clsx from 'clsx'
import { fmt, type Payoff, type PayoffSet } from '../api'

// Validated pair on the dark panel (#121826): lightness band, chroma, CVD and contrast all pass.
const EXPIRY = '#6d8cff'
const TODAY = '#d97706'

/** Payoff panel: structure toggle, leg table, key numbers and the P&L chart. */
export function PayoffPanel({ set, preferSpread = false }: { set: PayoffSet; preferSpread?: boolean }) {
  const [which, setWhich] = useState<'single' | 'spread'>(preferSpread && set.spread ? 'spread' : 'single')
  const p = which === 'spread' && set.spread ? set.spread : set.single
  return (
    <div className="space-y-3 rounded-lg bg-panel-2 p-3 text-xs">
      <div className="flex flex-wrap items-center gap-2">
        <span className="text-sm font-semibold">Payoff</span>
        <span className="text-muted">per {set.per}</span>
        {set.spread && (
          <div className="ml-auto flex rounded-md border border-line p-0.5">
            {(['single', 'spread'] as const).map((k) => (
              <button
                key={k}
                onClick={() => setWhich(k)}
                className={clsx('rounded px-2 py-0.5', which === k ? 'bg-panel text-text' : 'text-muted hover:text-text')}
              >
                {k === 'single' ? 'Single option' : 'Debit spread'}
              </button>
            ))}
          </div>
        )}
      </div>

      <LegTable p={p} />

      <div className="grid grid-cols-2 gap-x-4 gap-y-1 sm:grid-cols-4">
        <KV label="Break-even at expiry" value={p.breakevens.length ? p.breakevens.map((b) => fmt.n(b)).join(' / ') : '–'} />
        <KV label="Max profit" value={p.max_profit_unlimited ? 'Unlimited' : fmt.inr(p.max_profit)} tone="up" />
        <KV label="Max loss" value={p.max_loss_unlimited ? 'Unlimited' : fmt.inr(p.max_loss)} tone="down" />
        <KV label="Capital needed" value={p.capital == null ? 'Margin' : fmt.inr(p.capital)} title={p.capital_note} />
      </div>

      <PayoffChart p={p} />
      <p className="text-[11px] text-muted">
        Solid line: P&L at expiry. Dashed line: estimated value today (Black-Scholes at IV {fmt.pct(p.iv, 1)},{' '}
        {fmt.n(p.days_to_expiry, 1)} days left). {p.capital_note}.
      </p>
    </div>
  )
}

function KV({ label, value, tone, title }: { label: string; value: string; tone?: 'up' | 'down'; title?: string }) {
  return (
    <div title={title}>
      <div className="text-[11px] text-muted">{label}</div>
      <div className={clsx('num text-sm', tone === 'up' && 'text-up', tone === 'down' && 'text-down')}>{value}</div>
    </div>
  )
}

function LegTable({ p }: { p: Payoff }) {
  return (
    <table className="w-full text-left">
      <thead className="text-[11px] text-muted">
        <tr className="border-b border-line">
          <th className="py-1 font-normal">Leg</th>
          <th className="py-1 font-normal">Strike</th>
          <th className="py-1 text-right font-normal">Premium</th>
          <th className="py-1 text-right font-normal">Qty</th>
          <th className="py-1 text-right font-normal">Cash</th>
        </tr>
      </thead>
      <tbody className="num">
        {p.legs.map((l, i) => (
          <tr key={i} className="border-b border-line/40">
            <td className={clsx('py-1', l.side === 'BUY' ? 'text-up' : 'text-down')}>
              {l.side === 'BUY' ? 'Buy' : 'Sell'} {l.option_type}
            </td>
            <td className="py-1">{fmt.n(l.strike, l.strike % 1 ? 2 : 0)}</td>
            <td className="py-1 text-right">{fmt.n(l.premium)}</td>
            <td className="py-1 text-right">{l.qty}</td>
            <td className="py-1 text-right">{fmt.inr((l.side === 'BUY' ? -1 : 1) * l.premium * l.qty)}</td>
          </tr>
        ))}
        <tr>
          <td className="py-1 text-muted" colSpan={4}>
            Net {p.net_premium < 0 ? 'debit (you pay)' : 'credit (you receive)'}
          </td>
          <td className="py-1 text-right">{fmt.inr(p.net_premium)}</td>
        </tr>
      </tbody>
    </table>
  )
}

const W = 640
const H = 240
const PAD = { l: 64, r: 16, t: 14, b: 28 }

function niceTicks(lo: number, hi: number, n = 5): number[] {
  const span = hi - lo || 1
  const raw = span / n
  const mag = 10 ** Math.floor(Math.log10(raw))
  const step = [1, 2, 2.5, 5, 10].map((m) => m * mag).find((s) => s >= raw) ?? raw
  const out: number[] = []
  for (let v = Math.ceil(lo / step) * step; v <= hi + 1e-9; v += step) out.push(+v.toFixed(6))
  return out
}

/** Line chart of P&L vs underlying price: expiry (solid) and today (dashed), zero line, spot and break-evens. */
export function PayoffChart({ p }: { p: Payoff }) {
  const svgRef = useRef<SVGSVGElement>(null)
  const [hover, setHover] = useState<number | null>(null)
  const geo = useMemo(() => {
    const xs = p.curve.map((c) => c.s)
    const ys = p.curve.flatMap((c) => (c.today == null ? [c.expiry] : [c.expiry, c.today]))
    const x0 = Math.min(...xs)
    const x1 = Math.max(...xs)
    let y0 = Math.min(0, ...ys)
    let y1 = Math.max(0, ...ys)
    const padY = (y1 - y0) * 0.08 || 1
    y0 -= padY
    y1 += padY
    const sx = (v: number) => PAD.l + ((v - x0) / (x1 - x0 || 1)) * (W - PAD.l - PAD.r)
    const sy = (v: number) => PAD.t + (1 - (v - y0) / (y1 - y0 || 1)) * (H - PAD.t - PAD.b)
    const path = (key: 'expiry' | 'today') =>
      p.curve
        .filter((c) => c[key] != null)
        .map((c, i) => `${i ? 'L' : 'M'}${sx(c.s).toFixed(1)},${sy(c[key] as number).toFixed(1)}`)
        .join('')
    return { x0, x1, y0, y1, sx, sy, expiry: path('expiry'), today: path('today'), xt: niceTicks(x0, x1, 6), yt: niceTicks(y0, y1, 4) }
  }, [p])

  const onMove = (e: React.MouseEvent<SVGSVGElement>) => {
    const svg = svgRef.current
    if (!svg) return
    const r = svg.getBoundingClientRect()
    const x = ((e.clientX - r.left) / r.width) * W
    const v = geo.x0 + ((x - PAD.l) / (W - PAD.l - PAD.r)) * (geo.x1 - geo.x0)
    let best = 0
    p.curve.forEach((c, i) => {
      if (Math.abs(c.s - v) < Math.abs(p.curve[best].s - v)) best = i
    })
    setHover(x < PAD.l || x > W - PAD.r ? null : best)
  }

  const last = p.curve[p.curve.length - 1]
  const h = hover == null ? null : p.curve[hover]
  const tipLeft = h ? (geo.sx(h.s) / W) * 100 : 0

  return (
    <div className="relative">
      <div className="mb-1 flex gap-4 text-[11px] text-muted" aria-hidden>
        <span className="flex items-center gap-1.5">
          <svg width="18" height="6"><line x1="0" y1="3" x2="18" y2="3" stroke={EXPIRY} strokeWidth="2" /></svg> At expiry
        </span>
        <span className="flex items-center gap-1.5">
          <svg width="18" height="6"><line x1="0" y1="3" x2="18" y2="3" stroke={TODAY} strokeWidth="2" strokeDasharray="4 3" /></svg> Today (est.)
        </span>
      </div>
      <svg
        ref={svgRef}
        viewBox={`0 0 ${W} ${H}`}
        className="h-auto w-full touch-none select-none"
        role="img"
        aria-label={`Payoff chart. Break-even ${p.breakevens.join(', ') || 'none'}; max profit ${p.max_profit_unlimited ? 'unlimited' : p.max_profit}; max loss ${p.max_loss_unlimited ? 'unlimited' : p.max_loss}`}
        onMouseMove={onMove}
        onMouseLeave={() => setHover(null)}
      >
        {/* recessive grid + axes */}
        {geo.yt.map((v) => (
          <g key={`y${v}`}>
            <line x1={PAD.l} x2={W - PAD.r} y1={geo.sy(v)} y2={geo.sy(v)} stroke="var(--color-line)" strokeWidth={v === 0 ? 0 : 1} />
            <text x={PAD.l - 6} y={geo.sy(v) + 3} textAnchor="end" fontSize="10" fill="var(--color-muted)" className="num">
              {fmt.inr(v)}
            </text>
          </g>
        ))}
        {geo.xt.map((v) => (
          <text key={`x${v}`} x={geo.sx(v)} y={H - 8} textAnchor="middle" fontSize="10" fill="var(--color-muted)" className="num">
            {fmt.n(v, 0)}
          </text>
        ))}
        {/* zero line */}
        <line x1={PAD.l} x2={W - PAD.r} y1={geo.sy(0)} y2={geo.sy(0)} stroke="var(--color-muted)" strokeWidth="1" />
        {/* spot */}
        <line x1={geo.sx(p.spot)} x2={geo.sx(p.spot)} y1={PAD.t} y2={H - PAD.b} stroke="var(--color-muted)" strokeDasharray="2 3" />
        <text x={geo.sx(p.spot) + 4} y={PAD.t + 9} fontSize="10" fill="var(--color-muted)">
          spot {fmt.n(p.spot, 0)}
        </text>
        {/* series */}
        {geo.today && <path d={geo.today} fill="none" stroke={TODAY} strokeWidth="2" strokeDasharray="5 4" strokeLinejoin="round" />}
        <path d={geo.expiry} fill="none" stroke={EXPIRY} strokeWidth="2" strokeLinejoin="round" />
        {/* break-evens */}
        {p.breakevens
          .filter((b) => b >= geo.x0 && b <= geo.x1)
          .map((b) => (
            <g key={b}>
              <circle cx={geo.sx(b)} cy={geo.sy(0)} r="4" fill={EXPIRY} stroke="var(--color-panel-2)" strokeWidth="2" />
              <text x={geo.sx(b)} y={geo.sy(0) + 16} textAnchor="middle" fontSize="10" fill="var(--color-text)" className="num">
                BE {fmt.n(b, 0)}
              </text>
            </g>
          ))}
        {/* direct label at the right end of the expiry line */}
        <text x={W - PAD.r - 2} y={geo.sy(last.expiry) - 6} textAnchor="end" fontSize="10" fill="var(--color-text)">
          expiry
        </text>
        {/* hover crosshair */}
        {h && (
          <g>
            <line x1={geo.sx(h.s)} x2={geo.sx(h.s)} y1={PAD.t} y2={H - PAD.b} stroke="var(--color-text)" strokeOpacity="0.35" />
            <circle cx={geo.sx(h.s)} cy={geo.sy(h.expiry)} r="4" fill={EXPIRY} stroke="var(--color-panel-2)" strokeWidth="2" />
            {h.today != null && <circle cx={geo.sx(h.s)} cy={geo.sy(h.today)} r="4" fill={TODAY} stroke="var(--color-panel-2)" strokeWidth="2" />}
          </g>
        )}
      </svg>
      {h && (
        <div
          className="pointer-events-none absolute top-6 z-10 -translate-x-1/2 rounded-md border border-line bg-panel px-2 py-1 text-[11px] shadow-lg"
          style={{ left: `${Math.min(Math.max(tipLeft, 15), 85)}%` }}
        >
          <div className="num text-text">Underlying {fmt.n(h.s)}</div>
          <div className="num text-text">
            <span style={{ color: EXPIRY }}>━</span> At expiry {fmt.inr(h.expiry)}
          </div>
          {h.today != null && (
            <div className="num text-text">
              <span style={{ color: TODAY }}>┅</span> Today {fmt.inr(h.today)}
            </div>
          )}
        </div>
      )}
    </div>
  )
}
