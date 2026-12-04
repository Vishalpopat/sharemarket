import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import clsx from 'clsx'
import { X } from 'lucide-react'
import { api, fmt } from '../api'
import { Badge, Card, Empty, Stat } from '../components/ui'

export default function JournalPage() {
  const qc = useQueryClient()
  const q = useQuery({ queryKey: ['journal'], queryFn: api.journal, refetchInterval: 60000 })
  const taken = useMutation({
    mutationFn: ({ id, value }: { id: string; value: boolean }) => api.markTaken(id, value),
    onSuccess: () => qc.invalidateQueries({ queryKey: ['journal'] }),
  })

  const remove = useMutation({
    mutationFn: (id: string) => api.journalRemove(id),
    onSuccess: () => qc.invalidateQueries({ queryKey: ['journal'] }),
  })

  if (q.isLoading) return <Empty>Loading…</Empty>
  if (!q.data) return <Empty>Journal unavailable</Empty>
  const { summary, rows } = q.data

  return (
    <div className="space-y-5">
      <div>
        <h1 className="text-xl font-semibold">Journal</h1>
        <p className="text-sm text-muted">
          Suggestions you chose to track (click "Track in journal" on any suggestion). Each one is then marked against
          later candles automatically: did it trigger, hit its target or its stop. Paper trades are on their own page.
        </p>
      </div>

      <Card className="grid grid-cols-2 gap-4 p-4 sm:grid-cols-5">
        <Stat label="Closed tracked ideas" value={summary.closed} />
        <Stat label="Live win rate" value={fmt.pct(summary.win_rate)} />
        <Stat label="Avg stated confidence" value={fmt.pct(summary.avg_confidence)} />
        <Stat label="Live avg R" value={fmt.r(summary.avg_r)} tone={(summary.avg_r ?? 0) >= 0 ? 'up' : 'down'} />
        <Stat label="Taken by you" value={summary.taken ?? 0} />
      </Card>

      {rows.length === 0 ? (
        <Empty>Nothing tracked yet. Open a suggestion on the Signals page and click "Track in journal".</Empty>
      ) : (
        <Card className="overflow-x-auto">
          <table className="w-full min-w-[820px] text-sm">
            <thead className="text-left text-xs uppercase text-muted">
              <tr className="border-b border-line">
                <th className="px-3 py-2">Signal time</th>
                <th className="px-3 py-2">Symbol</th>
                <th className="px-3 py-2">Strategy</th>
                <th className="px-3 py-2">Contract</th>
                <th className="px-3 py-2 text-right">Conf.</th>
                <th className="px-3 py-2">Outcome</th>
                <th className="px-3 py-2 text-right">R</th>
                <th className="px-3 py-2 text-center">Taken</th>
                <th className="px-3 py-2" />
              </tr>
            </thead>
            <tbody>
              {rows.map((r) => {
                const o = r.payload.option
                return (
                  <tr key={r.id} className="border-b border-line/40">
                    <td className="px-3 py-1.5 text-muted">{fmt.time(r.payload.signal.bar_time)}</td>
                    <td className="px-3 py-1.5 font-medium">{r.symbol}</td>
                    <td className="px-3 py-1.5">{fmt.label(r.strategy)}</td>
                    <td className="num px-3 py-1.5">
                      <Badge tone={r.direction === 1 ? 'up' : 'down'}>
                        {o ? `${fmt.n(o.strike, 0)} ${o.option_type}` : r.direction === 1 ? 'LONG stock' : 'SHORT stock'}
                      </Badge>
                    </td>
                    <td className="num px-3 py-1.5 text-right">{fmt.pct(r.confidence)}</td>
                    <td className="px-3 py-1.5 text-muted">{r.outcome ?? 'open'}</td>
                    <td className={clsx('num px-3 py-1.5 text-right', (r.outcome_r ?? 0) >= 0 ? 'text-up' : 'text-down')}>
                      {fmt.r(r.outcome_r)}
                    </td>
                    <td className="px-3 py-1.5 text-center">
                      <input
                        type="checkbox"
                        checked={!!r.taken}
                        onChange={(e) => taken.mutate({ id: r.id, value: e.target.checked })}
                        className="accent-[#6d8cff]"
                      />
                    </td>
                    <td className="px-3 py-1.5">
                      <button onClick={() => remove.mutate(r.id)} className="text-muted hover:text-down" title="Remove from journal">
                        <X size={14} />
                      </button>
                    </td>
                  </tr>
                )
              })}
            </tbody>
          </table>
        </Card>
      )}
    </div>
  )
}
