import { useEffect, useMemo, useState } from 'react'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import clsx from 'clsx'
import { AlertTriangle, Check } from 'lucide-react'
import { api, type CategoryInfo, type Settings } from '../api'
import { Button, Card, Empty } from '../components/ui'
import { SymbolPicker } from '../components/SymbolPicker'

const GROUP_ORDER = ['Derivatives', 'Index', 'Banks', 'Sector']

export default function SettingsPage() {
  const qc = useQueryClient()
  const q = useQuery({ queryKey: ['settings'], queryFn: api.settings })
  const cats = useQuery({ queryKey: ['categories'], queryFn: api.categories, staleTime: 3600_000 })
  const [draft, setDraft] = useState<Settings | null>(null)
  useEffect(() => {
    if (q.data) setDraft(q.data)
  }, [q.data])

  const universeKey = draft && JSON.stringify([draft.indices, draft.categories, draft.category_mode, draft.fno_only, draft.extra_symbols, draft.excluded_symbols])
  const preview = useQuery({
    queryKey: ['preview', universeKey],
    queryFn: () => api.preview(draft!),
    enabled: !!draft,
    placeholderData: (prev) => prev,
  })

  const save = useMutation({
    mutationFn: (s: Settings) =>
      api.saveSettings({
        capital: s.capital, risk_pct: s.risk_pct, allow_0dte: s.allow_0dte, min_confidence: s.min_confidence,
        data_source: s.data_source, indices: s.indices, categories: s.categories, category_mode: s.category_mode,
        fno_only: s.fno_only, extra_symbols: s.extra_symbols, excluded_symbols: s.excluded_symbols,
        conf_high: s.conf_high, conf_medium: s.conf_medium, max_vix_for_buying: s.max_vix_for_buying ?? null,
        max_open_positions: s.max_open_positions, max_total_risk_pct: s.max_total_risk_pct,
        max_per_sector: s.max_per_sector, max_new_per_day: s.max_new_per_day,
        daily_loss_limit_pct: s.daily_loss_limit_pct, alerts_enabled: s.alerts_enabled,
        include_broker_positions: s.include_broker_positions,
        alert_min_confidence: s.alert_min_confidence,
      }),
    onSuccess: () => {
      qc.invalidateQueries({ queryKey: ['settings'] })
      qc.invalidateQueries({ queryKey: ['status'] })
    },
  })

  const grouped = useMemo(() => {
    const g: Record<string, CategoryInfo[]> = {}
    for (const c of cats.data?.categories ?? []) (g[c.group] ??= []).push(c)
    return GROUP_ORDER.filter((k) => g[k]).map((k) => [k, g[k]] as const)
  }, [cats.data])

  if (!draft) return <Empty>Loading…</Empty>
  const set = (patch: Partial<Settings>) => setDraft({ ...draft, ...patch })
  const toggleIn = (key: 'indices' | 'categories', v: string) =>
    set({ [key]: draft[key].includes(v) ? draft[key].filter((x) => x !== v) : [...draft[key], v] } as Partial<Settings>)
  const creds = draft.credentials ?? {}
  const count = preview.data?.count ?? 0
  const slowFor = draft.data_source.startsWith('mstock') ? 60 : 150

  return (
    <div className="max-w-5xl space-y-5">
      <h1 className="text-xl font-semibold">Settings</h1>

      {/* ---------------- data source */}
      <Card className="p-4">
        <SectionTitle title="Data source" hint="Where candles, prices and (with mStock) option chains come from" />
        <div className="grid gap-2 sm:grid-cols-3">
          {Object.entries(draft.sources ?? {}).map(([key, label]) => {
            const ok = creds[key]
            const active = draft.data_source === key
            return (
              <button
                key={key}
                disabled={!ok}
                onClick={() => set({ data_source: key })}
                className={clsx(
                  'rounded-lg border p-3 text-left text-sm transition disabled:cursor-not-allowed disabled:opacity-50',
                  active ? 'border-accent bg-accent/10' : 'border-line hover:bg-panel-2',
                )}
              >
                <div className="flex items-center justify-between font-medium">
                  {label}
                  {active && <Check size={15} className="text-accent" />}
                </div>
                <div className="mt-1 text-xs text-muted">
                  {key === 'yahoo'
                    ? 'No login. Daily history 6y, 5-min history ~60 days.'
                    : ok
                      ? `Credentials found. ${creds.totp_secret ? 'Auto login (TOTP secret set).' : 'Enter TOTP code daily.'}`
                      : `Add MSTOCK_${key === 'mstock_a' ? 'TYPEA' : 'TYPEB'}_API_KEY, MSTOCK_USERNAME, MSTOCK_PASSWORD to .env`}
                </div>
              </button>
            )
          })}
        </div>
      </Card>

      {/* ---------------- universe */}
      <Card className="space-y-4 p-4">
        <SectionTitle title="What to scan" hint="Indices plus stocks from the categories you pick" />

        <div>
          <Label>Indices</Label>
          <div className="flex flex-wrap gap-2">
            {(cats.data?.indices ?? ['NIFTY', 'BANKNIFTY', 'FINNIFTY', 'MIDCPNIFTY', 'SENSEX']).map((i) => (
              <Chip key={i} on={draft.indices.includes(i)} onClick={() => toggleIn('indices', i)}>
                {i}
              </Chip>
            ))}
          </div>
        </div>

        <div className="flex flex-wrap items-center gap-4">
          <div>
            <Label>When several categories are selected</Label>
            <div className="flex rounded-lg border border-line p-0.5 text-sm">
              {(['all', 'any'] as const).map((m) => (
                <button
                  key={m}
                  onClick={() => set({ category_mode: m })}
                  className={clsx('rounded-md px-3 py-1', draft.category_mode === m ? 'bg-panel-2 text-text' : 'text-muted')}
                >
                  {m === 'all' ? 'Match all (e.g. F&O AND Banks)' : 'Match any (combine lists)'}
                </button>
              ))}
            </div>
          </div>
          <label className="mt-4 flex items-center gap-2 text-sm">
            <input type="checkbox" checked={draft.fno_only} onChange={(e) => set({ fno_only: e.target.checked })} />
            Only F&O stocks <span className="text-xs text-muted">(only these have options)</span>
          </label>
        </div>

        {cats.isLoading && <div className="text-sm text-muted">Loading NSE category lists… (first time can take ~30s)</div>}
        {cats.isError && <div className="text-sm text-down">Could not load NSE category lists.</div>}
        {grouped.map(([group, list]) => (
          <div key={group}>
            <Label>{group}</Label>
            <div className="flex flex-wrap gap-2">
              {list.map((c) => (
                <Chip key={c.key} on={draft.categories.includes(c.key)} onClick={() => toggleIn('categories', c.key)}>
                  {c.label}
                  <span className="num ml-1.5 text-[10px] text-muted">{draft.fno_only ? c.fno_count : c.count}</span>
                </Chip>
              ))}
            </div>
          </div>
        ))}

        <div className="grid gap-4 sm:grid-cols-2">
          <SymbolPicker label="Always include" values={draft.extra_symbols} onChange={(v) => set({ extra_symbols: v })} />
          <SymbolPicker label="Always exclude" values={draft.excluded_symbols} onChange={(v) => set({ excluded_symbols: v })} />
        </div>

        <div className="rounded-lg bg-panel-2 p-3">
          <div className="mb-2 flex items-baseline gap-2 text-sm">
            <span className="font-semibold">Watchlist preview:</span>
            <span className="num">{count} symbols</span>
            {preview.isFetching && <span className="text-xs text-muted">updating…</span>}
          </div>
          {count > slowFor && (
            <div className="mb-2 flex gap-2 text-xs text-warn">
              <AlertTriangle size={14} className="shrink-0" />
              Large watchlist: a full scan may take longer than the 5-minute cycle
              {draft.data_source.startsWith('mstock') ? ' (mStock allows 1 data request per second)' : ''}. Consider narrowing it.
            </div>
          )}
          <div className="flex max-h-40 flex-wrap gap-1 overflow-y-auto">
            {(preview.data?.symbols ?? []).map((s) => (
              <span key={s.symbol} className="num rounded bg-panel px-1.5 py-0.5 text-[11px]" title={s.lot_size ? `lot ${s.lot_size}` : 'not in F&O'}>
                {s.symbol}
                {s.lot_size ? <span className="text-muted"> ·{s.lot_size}</span> : null}
              </span>
            ))}
          </div>
        </div>
      </Card>

      {/* ---------------- risk */}
      <Card className="grid gap-4 p-4 sm:grid-cols-2">
        <div className="sm:col-span-2">
          <SectionTitle title="Risk & sizing" />
        </div>
        <Field label="Trading capital (₹)">
          <input type="number" value={draft.capital} onChange={(e) => set({ capital: Number(e.target.value) })} className={inputCls} />
        </Field>
        <Field label="Risk per trade (% of capital)">
          <input
            type="number"
            step="0.25"
            value={+(draft.risk_pct * 100).toFixed(2)}
            onChange={(e) => set({ risk_pct: Number(e.target.value) / 100 })}
            className={inputCls}
          />
        </Field>
        <Field label="Hide suggestions below confidence (%)">
          <input
            type="number"
            value={Math.round(draft.min_confidence * 100)}
            onChange={(e) => set({ min_confidence: Number(e.target.value) / 100 })}
            className={inputCls}
          />
        </Field>
        <Field label="Allow expiry-day (0DTE) options after 13:00">
          <label className="flex items-center gap-2 text-sm">
            <input type="checkbox" checked={draft.allow_0dte} onChange={(e) => set({ allow_0dte: e.target.checked })} />
            {draft.allow_0dte ? 'Allowed' : 'Not allowed'}
          </label>
        </Field>
      </Card>

      {/* ---------------- confidence tiers, portfolio limits, alerts */}
      <Card className="grid gap-4 p-4 sm:grid-cols-3">
        <div className="sm:col-span-3">
          <SectionTitle title="Confidence tiers" hint="Used by the High / Medium / Low filter on the Signals page" />
        </div>
        <Field label="High confidence at or above (%)">
          <PctInput value={draft.conf_high ?? 0.8} onChange={(v) => set({ conf_high: v })} />
        </Field>
        <Field label="Medium confidence at or above (%)">
          <PctInput value={draft.conf_medium ?? 0.6} onChange={(v) => set({ conf_medium: v })} />
        </Field>
        <div className="self-end text-xs text-muted">Below Medium = Low.</div>

        <div className="sm:col-span-3">
          <SectionTitle title="Portfolio risk limits" hint="Suggestions that would break these are marked blocked (based on your open paper trades, plus real mStock positions if counted below)" />
        </div>
        <Field label="Max open positions">
          <NumInput value={draft.max_open_positions ?? 5} onChange={(v) => set({ max_open_positions: v })} />
        </Field>
        <Field label="Max total open risk (% of capital)">
          <PctInput value={draft.max_total_risk_pct ?? 0.05} onChange={(v) => set({ max_total_risk_pct: v })} />
        </Field>
        <Field label="Max positions per sector">
          <NumInput value={draft.max_per_sector ?? 2} onChange={(v) => set({ max_per_sector: v })} />
        </Field>
        <Field label="Max new trades per day">
          <NumInput value={draft.max_new_per_day ?? 3} onChange={(v) => set({ max_new_per_day: v })} />
        </Field>
        <Field label="Daily loss limit (% of capital)">
          <PctInput value={draft.daily_loss_limit_pct ?? 0.03} onChange={(v) => set({ daily_loss_limit_pct: v })} />
        </Field>
        <Field label="Count real mStock positions">
          <label className="flex items-center gap-2 text-sm">
            <input
              type="checkbox"
              checked={draft.include_broker_positions ?? false}
              onChange={(e) => set({ include_broker_positions: e.target.checked })}
            />
            {draft.include_broker_positions ? 'Yes: real positions use up the limits above' : 'No: paper trades only'}
          </label>
        </Field>
        <Field label="Skip option buying when India VIX above (blank = off)">
          <input
            type="number"
            value={draft.max_vix_for_buying ?? ''}
            onChange={(e) => set({ max_vix_for_buying: e.target.value === '' ? null : Number(e.target.value) })}
            className={inputCls}
          />
        </Field>

        <div className="sm:col-span-3">
          <SectionTitle title="Alerts" hint="Shown in the bell at the top; also sent to Telegram if TELEGRAM_BOT_TOKEN and TELEGRAM_CHAT_ID are in .env" />
        </div>
        <Field label="Alerts">
          <label className="flex items-center gap-2 text-sm">
            <input type="checkbox" checked={draft.alerts_enabled ?? true} onChange={(e) => set({ alerts_enabled: e.target.checked })} />
            {draft.alerts_enabled ?? true ? 'On' : 'Off'}
          </label>
        </Field>
        <Field label="Alert on new setups at or above confidence (%)">
          <PctInput value={draft.alert_min_confidence ?? 0.6} onChange={(v) => set({ alert_min_confidence: v })} />
        </Field>
      </Card>

      <EventsCard />

      <div className="flex items-center gap-3">
        <Button onClick={() => save.mutate(draft)} disabled={save.isPending}>
          {save.isPending ? 'Saving…' : 'Save settings'}
        </Button>
        {save.isSuccess && <span className="text-sm text-up">Saved. Backtests and scan refresh in the background.</span>}
        {save.isError && <span className="text-sm text-down">{(save.error as Error).message}</span>}
      </div>
    </div>
  )
}

const inputCls = 'num w-full rounded-lg border border-line bg-panel-2 px-3 py-1.5 text-sm outline-none focus:border-accent'

function SectionTitle({ title, hint }: { title: string; hint?: string }) {
  return (
    <div className="mb-3">
      <div className="text-sm font-semibold">{title}</div>
      {hint && <div className="text-xs text-muted">{hint}</div>}
    </div>
  )
}

function Label({ children }: { children: React.ReactNode }) {
  return <div className="mb-1.5 text-xs text-muted">{children}</div>
}

function Field({ label, children }: { label: string; children: React.ReactNode }) {
  return (
    <div>
      <Label>{label}</Label>
      {children}
    </div>
  )
}

function Chip({ on, onClick, children }: { on: boolean; onClick: () => void; children: React.ReactNode }) {
  return (
    <button
      onClick={onClick}
      className={clsx('rounded-md border px-2 py-1 text-xs transition', on ? 'border-accent bg-accent/15 text-text' : 'border-line text-muted hover:text-text')}
    >
      {children}
    </button>
  )
}


function NumInput({ value, onChange }: { value: number; onChange: (v: number) => void }) {
  return <input type="number" value={value} onChange={(e) => onChange(Number(e.target.value))} className={inputCls} />
}

function PctInput({ value, onChange }: { value: number; onChange: (v: number) => void }) {
  return (
    <input
      type="number"
      step="0.5"
      value={+(value * 100).toFixed(2)}
      onChange={(e) => onChange(Number(e.target.value) / 100)}
      className={inputCls}
    />
  )
}

function EventsCard() {
  const qc = useQueryClient()
  const q = useQuery({ queryKey: ['events'], queryFn: api.events })
  const [date, setDate] = useState('')
  const [label, setLabel] = useState('')
  const [symbol, setSymbol] = useState('')
  const add = useMutation({
    mutationFn: () => api.addEvent({ date, label, symbol: symbol || undefined }),
    onSuccess: () => {
      setLabel('')
      setSymbol('')
      qc.invalidateQueries({ queryKey: ['events'] })
    },
  })
  const remove = useMutation({
    mutationFn: (id: string) => api.removeEvent(id),
    onSuccess: () => qc.invalidateQueries({ queryKey: ['events'] }),
  })
  const events = q.data?.events ?? []
  return (
    <Card className="space-y-3 p-4">
      <SectionTitle
        title="Event calendar"
        hint="Results dates and holidays come from NSE automatically. Add your own (RBI policy, Budget, election results): suggestions holding through them get a warning."
      />
      <div className="flex flex-wrap items-end gap-2">
        <Field label="Date">
          <input type="date" value={date} onChange={(e) => setDate(e.target.value)} className={inputCls} />
        </Field>
        <Field label="Event">
          <input value={label} onChange={(e) => setLabel(e.target.value)} placeholder="e.g. RBI policy decision" className={inputCls} />
        </Field>
        <Field label="Symbol (blank = whole market)">
          <input value={symbol} onChange={(e) => setSymbol(e.target.value.toUpperCase())} className={inputCls} />
        </Field>
        <Button onClick={() => add.mutate()} disabled={!date || !label || add.isPending}>
          Add event
        </Button>
      </div>
      {add.isError && <div className="text-xs text-down">{(add.error as Error).message}</div>}
      <div className="max-h-64 overflow-y-auto rounded-lg border border-line">
        <table className="w-full text-xs">
          <tbody>
            {events.map((e, i) => (
              <tr key={(e.id ?? '') + e.date + e.label + i} className="border-b border-line/50">
                <td className="num px-2 py-1 text-muted">{e.date}</td>
                <td className="px-2 py-1">{e.symbol || 'Market'}</td>
                <td className="px-2 py-1">{e.label}</td>
                <td className="px-2 py-1 text-muted">{e.source}</td>
                <td className="px-2 py-1">
                  {e.source === 'you' && e.id && (
                    <button onClick={() => remove.mutate(e.id!)} className="text-muted hover:text-down">
                      remove
                    </button>
                  )}
                </td>
              </tr>
            ))}
            {events.length === 0 && (
              <tr>
                <td className="px-2 py-3 text-muted">No upcoming events.</td>
              </tr>
            )}
          </tbody>
        </table>
      </div>
    </Card>
  )
}
