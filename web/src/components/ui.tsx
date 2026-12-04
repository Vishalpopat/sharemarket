import clsx from 'clsx'
import type { ReactNode } from 'react'

export function Card({ children, className, onClick }: { children: ReactNode; className?: string; onClick?: () => void }) {
  return (
    <div
      onClick={onClick}
      className={clsx('rounded-xl border border-line bg-panel', onClick && 'cursor-pointer transition hover:border-accent/60', className)}
    >
      {children}
    </div>
  )
}

export function Badge({ children, tone = 'muted' }: { children: ReactNode; tone?: 'up' | 'down' | 'muted' | 'accent' | 'warn' }) {
  const tones = {
    up: 'bg-up/15 text-up',
    down: 'bg-down/15 text-down',
    muted: 'bg-panel-2 text-muted',
    accent: 'bg-accent/15 text-accent',
    warn: 'bg-warn/15 text-warn',
  }
  return <span className={clsx('inline-flex items-center rounded-md px-2 py-0.5 text-xs font-medium', tones[tone])}>{children}</span>
}

export function Button({ children, onClick, disabled, variant = 'primary' }: {
  children: ReactNode
  onClick?: () => void
  disabled?: boolean
  variant?: 'primary' | 'ghost'
}) {
  return (
    <button
      onClick={onClick}
      disabled={disabled}
      className={clsx(
        'inline-flex items-center gap-2 rounded-lg px-3 py-1.5 text-sm font-medium transition disabled:opacity-50',
        variant === 'primary' ? 'bg-accent text-white hover:bg-accent/85' : 'border border-line text-text hover:bg-panel-2',
      )}
    >
      {children}
    </button>
  )
}

export function Stat({ label, value, tone, hint }: { label: string; value: ReactNode; tone?: 'up' | 'down'; hint?: string }) {
  return (
    <div title={hint}>
      <div className="text-[11px] uppercase tracking-wide text-muted">{label}</div>
      <div className={clsx('num text-sm', tone === 'up' && 'text-up', tone === 'down' && 'text-down')}>{value}</div>
    </div>
  )
}

export function ConfidenceMeter({ percent, grade }: { percent: number; grade: string }) {
  const tone = grade === 'High' ? 'bg-up' : grade === 'Medium' ? 'bg-accent' : 'bg-warn'
  return (
    <div className="w-full">
      <div className="mb-1 flex items-baseline justify-between">
        <span className="num text-lg font-semibold">{percent}%</span>
        <span className="text-xs text-muted">{grade}</span>
      </div>
      <div className="h-1.5 w-full rounded-full bg-panel-2">
        <div className={clsx('h-1.5 rounded-full', tone)} style={{ width: `${Math.min(100, Math.max(0, percent))}%` }} />
      </div>
    </div>
  )
}

export function Empty({ children }: { children: ReactNode }) {
  return <div className="rounded-xl border border-dashed border-line p-10 text-center text-sm text-muted">{children}</div>
}
