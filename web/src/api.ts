export type Side = 'LONG' | 'SHORT'

export interface SignalCore {
  strategy: string
  symbol: string
  style: 'intraday' | 'positional'
  interval: string
  direction: 1 | -1
  side: Side
  bar_time: string
  entry: number
  stop: number
  target1: number
  target2: number
  risk: number
  entry_type: 'stop' | 'market'
  valid_bars: number
  max_hold_bars: number
  regime: string
  reasons: string[]
}

export interface Confidence {
  probability: number
  percent: number
  expectancy_r: number
  grade: 'High' | 'Medium' | 'Low' | 'Low sample'
  strategy_trades: number
  symbol_trades: number
  regime_trades: number
  raw_regime_win_rate: number | null
}

export interface PayoffLeg {
  side: 'BUY' | 'SELL'
  option_type: 'CE' | 'PE'
  strike: number
  premium: number
  qty: number
}

export interface Payoff {
  legs: PayoffLeg[]
  spot: number
  net_premium: number
  breakevens: number[]
  max_profit: number | null
  max_profit_unlimited: boolean
  max_loss: number | null
  max_loss_unlimited: boolean
  capital: number | null
  capital_note: string
  days_to_expiry: number
  iv: number
  curve: { s: number; expiry: number; today: number | null }[]
}

export interface PayoffSet {
  per: string
  single: Payoff
  spread?: Payoff
}

export interface OptionTrade {
  underlying: string
  option_type: 'CE' | 'PE'
  strike: number
  expiry: string
  days_to_expiry: number
  iv: number
  iv_source: string
  lot_size: number
  premium_entry: number
  premium_stop: number
  premium_t1: number
  premium_t2: number
  delta: number
  theta_per_day: number
  lots: number | null
  capital_required: number | null
  max_loss: number | null
  notes: string[]
  iv_rank?: number | null
  structure?: 'single_option' | 'debit_spread'
  structure_reason?: string
  spread?: { buy_strike: number; sell_strike: number; debit: number; max_profit: number; cost_saving_pct: number | null; sell_premium?: number }
  payoff?: PayoffSet
  liquidity?: { checked: boolean; liquid?: boolean; oi?: number; volume?: number; as_of?: string; note?: string; alternative_strike?: number }
}

export interface Check {
  type: 'regime' | 'vix' | 'event' | 'replay'
  level: 'block' | 'warn' | 'info'
  message: string
}

export interface RiskCheck {
  allowed: boolean
  reasons: string[]
  sector: string
  trade_risk: number
}

export interface SignalRow {
  id: string
  status: 'pending' | 'triggered'
  spot: number
  generated_at: string
  signal: SignalCore
  strategy_description: string
  confidence: Confidence
  option: OptionTrade | null // null when the stock has no F&O contracts
  rank_score: number
  confluence: string[]
  checks?: Check[]
  blocked?: boolean
  risk?: RiskCheck
}

export interface Pick extends Omit<SignalRow, 'status' | 'generated_at' | 'strategy_description' | 'confidence' | 'rank_score' | 'confluence'> {
  symbol: string
  setups: string[]
  setup_labels: string[]
  reasons: string[]
  sector: string | null
  momentum_12_1_pct: number
  pct_of_52w_high: number
  ret_6m_pct: number
  lot_size: number | null
  research: Record<string, { win_rate: number; avg_ret_pct: number; months: number; years_positive: string; older_win_rate?: number; older_avg_ret_pct?: number } | null>
  confidence: { probability: number; source: string }
}

export interface PicksResponse {
  as_of: string | null
  sessions_since?: number
  hold_sessions?: number
  best_sector?: string | null
  universe_size?: number
  picks: Pick[]
  setups?: Record<string, string>
}

export interface Portfolio {
  state: { open_positions: number; open_risk: number; open_risk_pct: number | null; new_today: number; pnl_today: number; pnl_today_pct: number | null; sectors: Record<string, number>; open_symbols: string[] }
  limits: { max_open_positions: number; max_total_risk_pct: number; max_per_sector: number; max_new_per_day: number; daily_loss_limit_pct: number }
  capital: number
  real?: { available: boolean; positions: number; counted: boolean }
}

export interface BrokerPosition {
  symbol: string
  name: string
  exchange: string
  product: string | null
  instrument: string
  option_type: string | null
  strike: number | null
  expiry: string | null
  qty: number
  avg_price: number
  lot_size: number | null
  ltp: number | null
  pnl: number | null
}

export interface BrokerHolding {
  name: string
  isin: string | null
  qty: number
  avg_price: number
  ltp: number | null
  close: number | null
  pnl: number | null
}

export interface BrokerAccount {
  available: boolean
  positions: BrokerPosition[]
  holdings: BrokerHolding[]
  error: string | null
  fetched_at: string | null
}

export interface MarketEvent {
  id?: string
  date: string
  symbol: string | null
  label: string
  kind: 'results' | 'corporate' | 'holiday' | 'macro'
  source: string
}

export interface AlertRow {
  id: number
  created_at: string
  kind: 'suggestion' | 'paper'
  level: 'info' | 'good' | 'warn'
  title: string
  body: string
  link: string
}

export interface Stats {
  trades: number
  wins?: number
  win_rate?: number
  avg_r?: number
  expectancy_r?: number
  avg_win_r?: number
  avg_loss_r?: number
  profit_factor?: number | null
  total_r?: number
  max_drawdown_r?: number
  t1_hit_rate?: number
  avg_bars_held?: number
}

export interface StrategySummary {
  name: string
  style: string
  interval: string
  description: string
  computed_at: string | null
  overall: Stats
  recent: Stats
  long: Stats
  short: Stats
}

export interface TradeRow {
  strategy: string
  symbol: string
  direction: number
  regime: string
  entry_time: string
  exit_time: string
  entry: number
  stop: number
  exit: number
  r: number
  exit_reason: string
  bars_held: number
  win: boolean
}

export interface PaperTrade {
  id: number
  created_at: string
  signal_id: string | null
  symbol: string
  strategy: string
  style: string
  direction: 1 | -1
  instrument: 'OPTION' | 'STOCK'
  option_type: 'CE' | 'PE' | null
  strike: number | null
  expiry: string | null
  iv: number | null
  lots: number | null
  lot_size: number | null
  qty: number
  entry_price: number
  entry_underlying: number | null
  stop: number
  target1: number
  target2: number
  prem_stop: number | null
  prem_t1: number | null
  prem_t2: number | null
  status: 'open' | 'closed'
  exit_price: number | null
  exit_time: string | null
  exit_reason: string | null
  note: string | null
  // live marks
  spot: number | null
  buy_value: number
  current_price: number | null
  price_source: 'live' | 'model' | 'exit' | 'unavailable'
  current_value: number | null
  pnl: number | null
  pnl_pct: number | null
  r_now: number | null
  level_status: string
  days_held: number
  days_to_expiry: number | null
}

export interface PaperSummary {
  open_positions: number
  invested: number
  current_value: number
  unrealized_pnl: number
  realized_pnl: number
  total_pnl: number
  closed_trades: number
  win_rate: number | null
  avg_win: number | null
  avg_loss: number | null
}

export interface Snapshot {
  symbol: string
  kind: 'EQ' | 'INDEX'
  spot: number
  last_close: number
  last_close_date: string
  change_1d_pct: number | null
  change_5d_pct: number | null
  change_1m_pct: number | null
  trend: string
  regime: string
  rsi14: number
  adx14: number
  atr14: number
  atr_pct: number
  ema20: number
  ema50: number
  ema200: number | null
  high_52w: number
  low_52w: number
  from_52w_high_pct: number
  from_52w_low_pct: number
  hv20_pct: number | null
  india_vix: number | null
  fno: boolean
  lot_size: number | null
  in_watchlist: boolean
}

export interface SymbolStrategy {
  name: string
  style: string
  description: string
  overall: Stats
  recent: Stats
  long: Stats
  short: Stats
  last_trades: TradeRow[]
}

export interface AnalyzeResult {
  snapshot: Snapshot
  setups: SignalRow[]
  strategies: SymbolStrategy[]
  analyzed_at: string
}

export interface StrategyDetail extends StrategySummary {
  by_regime: Record<string, Stats>
  by_symbol: Record<string, Stats>
  equity_curve: { time: string; r: number }[]
  trades: TradeRow[]
}

export interface Status {
  broker: string
  broker_label: string
  source_error: string | null
  broker_logged_in: boolean
  scanned_at: string | null
  scanning: boolean
  backtesting: boolean
  error: string | null
  market_open: boolean
  orders_enabled?: boolean
  read_only_message?: string
  now: string
}

export interface Settings {
  capital: number
  risk_pct: number
  allow_0dte: boolean
  min_confidence: number
  data_source: string
  indices: string[]
  categories: string[]
  category_mode: 'any' | 'all'
  fno_only: boolean
  extra_symbols: string[]
  excluded_symbols: string[]
  watchlist: string[]
  sources?: Record<string, string>
  credentials?: Record<string, boolean>
  active_source?: string
  conf_high?: number
  conf_medium?: number
  max_vix_for_buying?: number | null
  max_open_positions?: number
  max_total_risk_pct?: number
  max_per_sector?: number
  max_new_per_day?: number
  daily_loss_limit_pct?: number
  alerts_enabled?: boolean
  include_broker_positions?: boolean
  alert_min_confidence?: number
}

export interface SymbolHit {
  symbol: string
  company: string
  fno: boolean
  lot_size: number | null
  kind: 'EQ' | 'INDEX'
}

export interface CategoryInfo {
  key: string
  label: string
  group: string
  count: number
  fno_count: number
}

export interface JournalRow {
  id: string
  created_at: string
  symbol: string
  strategy: string
  style: string
  direction: number
  confidence: number
  payload: SignalRow
  outcome: string | null
  outcome_r: number | null
  closed_at: string | null
  taken: number
  note: string | null
}

export interface ChartData {
  candles: { time: number; open: number; high: number; low: number; close: number }[]
  overlays: Record<string, { time: number; value: number }[]>
}

async function req<T>(path: string, init?: RequestInit): Promise<T> {
  const res = await fetch(path, { headers: { 'Content-Type': 'application/json' }, ...init })
  if (!res.ok) throw new Error(`${res.status} ${await res.text()}`)
  return res.json() as Promise<T>
}

export const api = {
  status: () => req<Status>('/api/status'),
  signals: () => req<{ scanned_at: string | null; signals: SignalRow[] }>('/api/signals'),
  scan: () => req('/api/signals/scan', { method: 'POST' }),
  strategies: () => req<StrategySummary[]>('/api/strategies'),
  strategy: (name: string) => req<StrategyDetail>(`/api/strategies/${name}`),
  runBacktests: (strategies?: string[]) =>
    req<{ started: boolean }>('/api/backtests/run', { method: 'POST', body: JSON.stringify({ strategies }) }),
  chart: (symbol: string, interval: string) =>
    req<ChartData>(`/api/chart/${encodeURIComponent(symbol)}?interval=${interval}`),
  analyze: (symbol: string) => req<AnalyzeResult>(`/api/analyze/${encodeURIComponent(symbol)}`),
  paper: () => req<{ summary: PaperSummary; open: PaperTrade[]; closed: PaperTrade[] }>('/api/paper'),
  paperOpen: (body: { row: SignalRow; lots?: number; qty?: number; entry_price?: number; note?: string }) =>
    req<{ id: number }>('/api/paper', { method: 'POST', body: JSON.stringify(body) }),
  paperExit: (id: number, price?: number) =>
    req<{ ok: boolean; exit_price: number }>(`/api/paper/${id}/exit`, { method: 'POST', body: JSON.stringify({ price }) }),
  paperDelete: (id: number) => req<{ ok: boolean }>(`/api/paper/${id}`, { method: 'DELETE' }),
  settings: () => req<Settings>('/api/settings'),
  categories: () => req<{ categories: CategoryInfo[]; indices: string[] }>('/api/universe/categories'),
  search: (q: string) =>
    req<{ results: SymbolHit[] }>(`/api/universe/search?q=${encodeURIComponent(q)}&limit=10`),
  preview: (s: Partial<Settings>) =>
    req<{ count: number; symbols: { symbol: string; lot_size: number | null }[] }>('/api/universe/preview', {
      method: 'POST',
      body: JSON.stringify(s),
    }),
  saveSettings: (s: Partial<Settings>) => req<Settings>('/api/settings', { method: 'PUT', body: JSON.stringify(s) }),
  journal: () =>
    req<{ summary: { closed: number; win_rate?: number; avg_confidence?: number; avg_r?: number; taken?: number }; rows: JournalRow[] }>(
      '/api/journal',
    ),
  brokerLogin: (totp: string) => req<{ ok: boolean }>('/api/broker/login', { method: 'POST', body: JSON.stringify({ totp }) }),
  markTaken: (id: string, taken: boolean) =>
    req('/api/journal/taken', { method: 'POST', body: JSON.stringify({ id, taken }) }),
  track: (row: SignalRow, note = '') =>
    req<{ ok: boolean }>('/api/journal/track', { method: 'POST', body: JSON.stringify({ row, note }) }),
  journalRemove: (id: string) => req<{ ok: boolean }>('/api/journal/remove', { method: 'POST', body: JSON.stringify({ id }) }),
  patterns: (p: Record<string, string | number | boolean | undefined>) => {
    const qs = new URLSearchParams(
      Object.entries(p)
        .filter(([, v]) => v !== undefined && v !== '' && v !== 'all')
        .map(([k, v]) => [k, String(v)]),
    )
    return req<PatternResponse>(`/api/patterns?${qs}`)
  },
  runPatterns: () => req<{ started: boolean }>('/api/patterns/run', { method: 'POST' }),
  picks: () => req<PicksResponse>('/api/picks'),
  portfolio: () => req<Portfolio>('/api/portfolio'),
  brokerAccount: (refresh = false) => req<BrokerAccount>(`/api/broker/positions${refresh ? '?refresh=true' : ''}`),
  events: () => req<{ events: MarketEvent[] }>('/api/events'),
  addEvent: (e: { date: string; label: string; symbol?: string }) =>
    req<MarketEvent>('/api/events', { method: 'POST', body: JSON.stringify(e) }),
  removeEvent: (id: string) => req<{ ok: boolean }>(`/api/events/${encodeURIComponent(id)}`, { method: 'DELETE' }),
  alerts: (after = 0) => req<{ alerts: AlertRow[]; telegram: boolean }>(`/api/alerts?after=${after}`),
  forwardTest: () =>
    req<{
      summary: { closed: number; win_rate?: number; avg_confidence?: number; avg_r?: number }
      by_confidence: { range: string; n: number; stated: number; actual_win_rate: number; avg_r: number }[]
    }>('/api/forward-test'),
}

export const fmt = {
  n: (v: number | null | undefined, d = 2) =>
    v == null || Number.isNaN(v) ? '–' : v.toLocaleString('en-IN', { minimumFractionDigits: d, maximumFractionDigits: d }),
  pct: (v: number | null | undefined, d = 0) => (v == null ? '–' : `${(v * 100).toFixed(d)}%`),
  r: (v: number | null | undefined) => (v == null ? '–' : `${v >= 0 ? '+' : ''}${v.toFixed(2)}R`),
  inr: (v: number | null | undefined) =>
    v == null ? '–' : `₹${v.toLocaleString('en-IN', { maximumFractionDigits: 0 })}`,
  time: (iso: string | null | undefined) =>
    iso ? new Date(iso).toLocaleString('en-IN', { timeZone: 'Asia/Kolkata', day: '2-digit', month: 'short', hour: '2-digit', minute: '2-digit' }) : '–',
  date: (iso: string) => new Date(iso).toLocaleDateString('en-IN', { timeZone: 'Asia/Kolkata', day: '2-digit', month: 'short' }),
  label: (s: string) => s.replace(/_/g, ' '),
}

export interface PatternStats {
  n: number
  wins: number
  win_rate: number | null
  avg_r: number | null
  symbols: number
}

export interface Pattern {
  id: string
  group: 'indices' | 'fno_stocks'
  profile: string
  profile_label: string
  direction: 1 | -1
  side: string
  atoms: string[]
  description: string
  uses_option_chain: boolean
  discovery: PatternStats
  validation: PatternStats
  base_disc: number
  base_val: number
  p_value: number | null
  p_adjusted: number | null
  status: 'validated' | 'promising' | 'insufficient data' | 'rejected'
  by_year: Record<string, { n: number; win_rate: number }>
  recent: { symbol: string; date: string }[]
  firing_now: string[]
}

export interface PatternResponse {
  meta: null | {
    generated_at: string
    source: string
    groups: Record<string, { rows: number; symbols: number; from: string; to: string; split_date: string; rules_tested: number; shortlisted: number; seconds: number }>
    counts: Record<string, number>
  }
  rules: Pattern[]
  total?: number
  run: { running: boolean; error: string | null; started_at: string | null }
  profiles: Record<string, { label: string; k_target: number; k_stop: number; hold: number }>
}
