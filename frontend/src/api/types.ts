// Response shapes of the Shadow Portfolio API (/api/v1). Money and NAVs arrive as decimal strings;
// returns, weights and ratios as fractions (0.0123 = 1.23%).

export type Role = "participant" | "admin" | "reviewer" | "compliance" | "operator";
export type Money = string;

export interface PublicConfig {
  auth_mode: "dev" | "oidc";
  oidc: { issuer: string; client_id: string; audience: string } | null;
  version: string;
  environment: string;
  idle_timeout_minutes?: number;
  brand?: "ink" | "evergreen";
  ai_insights?: boolean;
}

export interface AiSummary {
  text: string;
  model: string;
  entries: number;
  total_entries: number;
  as_of: string;
  created_at: string;
  /** "you", the name of whoever asked for it, or null when that person is hidden from you */
  by: string | null;
}

export interface AiProviderInfo {
  id: string;
  label: string;
  needs_key: boolean;
  needs_base_url: boolean;
  default_model: string;
  model_hint: string;
  base_url_hint: string;
}

export interface AiStatus {
  enabled: boolean;
  provider: string;
  model: string;
  base_url: string | null;
  api_version: string | null;
  has_key: boolean;
  hint: string | null;
  store: "vault" | "file";
  providers: AiProviderInfo[];
}

export interface CohortInfo {
  id: string;
  name: string;
  scheme_id: string;
  status: "draft" | "active" | "closed";
  start_date: string;
  end_date: string;
  last_run_date: string | null;
  real_fund_visibility: "none" | "mix" | "holdings";
  reviewer_visibility: "live" | "monthly" | "end";
}

export interface Me {
  id: string;
  name: string;
  subject: string;
  roles: Role[];
  portfolios: { id: string; code: string; display_name: string; cohort_id: string; cohort: string | null }[];
  cohorts: CohortInfo[];
}

export type Period = "1D" | "1W" | "1M" | "3M" | "Start";
export type Returns = Record<Period, number | null>;

export interface RiskSet {
  annualised_return: number;
  volatility: number;
  sharpe: number;
  sortino: number;
  max_drawdown: number;
  excess_return: number;
  tracking_error: number;
  information_ratio: number;
  beta: number;
  alpha: number;
}

export interface Breach {
  id: number;
  rule_id: string;
  rule_name: string;
  severity: "hard" | "soft";
  kind: string;
  opened_on: string;
  cure_by: string;
  closed_on: string | null;
  worst_value: number;
  limit: number;
  subject: string;
  code?: string;
  portfolio_id?: string;
  compliance?: ReviewBrief | null;
}

export type Decision = "accepted" | "action_required" | "escalated";
export interface ReviewBrief {
  decision: Decision | "pending";
  comment?: string;
  at?: string;
  reviewer?: string;
}

export interface PortfolioHead {
  id: string;
  code: string;
  kind: "shadow" | "real_fund";
  display_name: string;
  cohort: { id: string; name: string; start_date: string; end_date: string };
  scheme: { id: string; name: string; category: string; benchmark: string };
}

export interface Overview {
  portfolio: PortfolioHead;
  manager?: string | null;
  as_of: string | null;
  navs: Record<string, Money>;
  primary_plan: string;
  net_assets: Money;
  plans: Record<string, { units: Money; net_assets: Money; nav: Money; ter: string }>;
  returns: { you: Returns; fund: Returns; benchmark: Returns };
  risk: { vs_fund: RiskSet | null; vs_benchmark: RiskSet | null };
  buckets: Record<string, Money>;
  build_up: Record<string, Money>;
  liquid_assets: Money;
  limits: { total: number; breach: number; warn: number; open_breaches: Breach[] };
  stale_prices: string[];
  compliance?: {
    action_required: { kind: "override" | "breach"; id: string; title: string; comment: string; at: string }[];
    escalated: number;
  };
  fund_mix: { as_of: string; buckets: Record<string, number>; disclosure: string | null } | null;
  viewer: { owner: boolean; can_trade: boolean };
}

export interface Series {
  dates: string[];
  you: number[];
  fund: number[];
  benchmark: number[];
  labels: { fund: string; benchmark: string };
}

export interface HoldingRow {
  id: string;
  name?: string;
  symbol?: string;
  asset_class?: string;
  sector?: string | null;
  market_cap?: string | null;
  rating?: string | null;
  issuer?: string | null;
  currency?: string;
  maturity?: string | null;
  expiry?: string | null;
  lot_size?: number;
  quantity: Money;
  price?: Money;
  market_value?: Money;
  accrued?: Money;
  exposure?: Money;
  weight: number;
  fund_weight: number | null;
  unrealised?: Money;
  purpose?: string | null;
  stale?: boolean;
}

export interface Holdings {
  as_of: string | null;
  net_assets: Money;
  rows: HoldingRow[];
  compared: boolean;
}

export interface RuleRow {
  id: string;
  name: string;
  type: string;
  source: string; // "SEBI" or "House", as written in the rule pack
  severity: "hard" | "soft";
  direction: "max" | "min";
  limit: string;
  value: string;
  status: "ok" | "warn" | "breach";
  subject: string;
  detail: string;
  citation: string;
}

export interface Limits {
  as_of: string | null;
  rules: RuleRow[];
  breaches: Breach[];
}

export interface LadderRow {
  day: string;
  opening: Money;
  unit_flows: Money;
  trade_settlement: Money;
  income_and_maturities: Money;
  closing: Money;
}

export interface Liquidity {
  as_of: string | null;
  net_assets: Money;
  build_up: Record<string, Money>;
  liquid_assets: Money;
  margin_required: Money;
  stress: { days_25: string; days_50: string; excluded_weight: string };
  ladder: LadderRow[];
  counters: Record<string, Money>;
  flows: { date: string; inflow: Money; outflow: Money; net_assets: Money }[];
  corporate_actions: {
    instrument_id: string;
    name: string;
    kind: string;
    ex_date: string;
    pay_date: string | null;
    value: Money;
    note: string;
  }[];
}

export interface OrderRow {
  id: string;
  instrument_id: string;
  instrument: string;
  side: "buy" | "sell";
  quantity: Money | null;
  amount: Money | null;
  purpose: string | null;
  trade_date: string;
  status: string;
  filled_quantity: Money;
  filled_amount: Money;
  sessions_tried: number;
  valid_sessions: number;
  reason: string;
  journal_id: string;
  placed_at: string;
}

export interface JournalEntry {
  id: string;
  seq: number;
  order_id: string | null;
  order_status: string | null;
  instrument_id: string;
  side: "buy" | "sell";
  summary: string;
  thesis: string;
  conviction: number;
  horizon: string;
  exit_trigger: string;
  override_reason: string | null;
  created_at: string;
  hash: string;
  since_entry: { instrument: number; benchmark: number; excess: number } | null;
  notes: { id: number; kind: string; text: string; outcome: string | null; created_at: string }[];
  compliance: ReviewBrief | null;
}

export interface Journal {
  total: number;
  entries: JournalEntry[];
}

export interface Instrument {
  id: string;
  name: string;
  symbol: string;
  asset_class: string;
  sector: string | null;
  market_cap: string | null;
  rating: string | null;
  issuer: string | null;
  currency: string;
  maturity: string | null;
  expiry: string | null;
  lot_size: number;
  last_price: number | null;
}

export interface CheckLine {
  id: string;
  name: string;
  source: string;
  severity: "hard" | "soft";
  limit: string;
  direction: "max" | "min";
  before: { value: string; status: string; subject: string };
  after: { value: string; status: string; subject: string };
  blocks: boolean;
  needs_override: boolean;
}

export interface OrderCheck {
  instrument: string;
  estimated_quantity: string;
  estimated_price: string;
  estimated_value: string;
  estimated_costs: Record<string, string>;
  estimated_impact_bps: string;
  days_of_volume: string;
  problems: string[];
  checks: CheckLine[];
  impact: { label: string; before: string; after: string }[];
  blocked: boolean;
}

export interface LeaderRow extends RiskSet {
  portfolio_id: string;
  code: string;
  kind: "shadow" | "real_fund";
  name: string;
  participant?: string | null;
  nav: number;
  net_assets: Money | null;
  returns: Returns;
  total_return: number;
  sessions: number;
  active_t_stat: number;
  excess_ci_low: number;
  excess_ci_high: number;
  turnover: number | null;
  active_share: number | null;
  breaches: number;
  open_breaches: number;
  decisions: number;
  hit_rate: number | null;
  trading_costs: Money | null;
  expenses: Money | null;
  rank?: number;
  verdict: Verdict | null;
}

export type Verdict = "ahead" | "behind" | "inconclusive" | "too_early";
export type RankBy = "return" | "excess" | "information_ratio" | "sharpe";

export interface Leaderboard {
  as_of: string | null;
  vs: "fund" | "benchmark";
  rank_by: RankBy;
  comparison_label: string;
  rows: LeaderRow[];
  participants: number;
  beating_comparison: number;
  clearly_ahead: number;
  clearly_behind: number;
}

export interface Attribution {
  start: string;
  end: string;
  portfolio_return: number;
  comparison_return: number;
  excess: number;
  explained: number;
  trading_costs_fees: number;
  segments: { segment: string; allocation: number; selection: number; total: number; avg_weight: number; avg_weight_fund: number }[];
  by_bucket: Record<string, { allocation: number; selection: number }>;
}

export interface DecisionQuality {
  decisions: number;
  scored: number;
  by_conviction: Record<string, { decisions: number; hit_rate: number; avg_excess: number }>;
  conviction_correlation: number;
  overrides: number;
}

export interface CohortSeries {
  series: { portfolio_id: string; code: string; kind: string; dates: string[]; nav: number[] }[];
  benchmark: { dates: string[]; level: number[] };
  labels: { fund: string; benchmark: string };
}

export interface AuditEvent {
  seq: number;
  at: string;
  actor: string;
  action: string;
  entity: string;
  entity_id: string;
  ip: string | null;
  payload: Record<string, unknown>;
  hash: string;
  prev_hash: string;
  actor_name: string | null;
  portfolio_code: string | null;
}

// ---------------------------------------------------------------- compliance
export interface ReviewRecord {
  id: number;
  decision: Decision;
  comment: string;
  reviewer: string;
  at: string;
  history: { id: number; decision: Decision; comment: string; reviewer: string; at: string }[];
}

export interface ComplianceItem {
  kind: "override" | "breach";
  id: string;
  portfolio_id: string;
  code: string;
  participant: string | null;
  on: string;
  title: string;
  detail: string;
  thesis?: string;
  order_status?: string | null;
  rules?: { name: string; limit: string; direction: string; before: string; after: string; subject: string }[];
  worst_value?: number;
  limit?: number;
  severity?: "hard" | "soft";
  cure_by?: string;
  closed_on?: string | null;
  overdue: boolean;
  open: boolean;
  review: ReviewRecord | null;
  waiting_days: number | null;
  late: boolean;
}

export interface ComplianceQueue {
  as_of: string;
  sla_days: number;
  items: ComplianceItem[];
  counts: {
    pending: number;
    pending_overrides: number;
    pending_breaches: number;
    late: number;
    action_required: number;
    escalated: number;
    overdue_breaches: number;
    total: number;
  };
}

// ---------------------------------------------------------------- operations
export interface OpsStatus {
  checked_at: string;
  level: "ok" | "warning" | "error";
  expected_through: string | null;
  daily_at: string;
  problems: { severity: "warning" | "error"; text: string }[];
  cohorts: { id: string; name: string; status: string; last_run_date: string | null; end_date: string; sessions_behind: number }[];
  schemes: { id: string; name: string; benchmark: string; last_nav: string | null; last_benchmark: string | null }[];
  data: { last_prices: string | null; last_fx: string | null; calendar_end: string | null };
  unclassified_equities: number;
  runs: { id: number; kind: string; status: string; started_at: string; finished_at: string | null; detail: Record<string, unknown>; error: string | null }[];
}

// ---------------------------------------------------------------- administration
export interface AdminUser {
  id: string;
  subject: string;
  name: string;
  email: string | null;
  roles: Role[];
  last_seen_at: string | null;
}

export interface AdminCohort extends CohortInfo {
  start_mode: "copy" | "cash";
  participants: number;
}

export interface AdminCohortDetail extends AdminCohort {
  portfolios: { id: string; code: string; display_name: string; user_id: string; name: string; email: string | null; last_seen_at: string | null }[];
}

export interface SchemeInfo {
  id: string;
  name: string;
  benchmark: string;
}

export type CallKind = "hire" | "shortlist" | "watch" | "not_now";
/** Leadership's call on a fund manager. Visible to leadership only. */
export interface ManagerCall {
  id: number;
  call: CallKind;
  reason: string;
  as_of: string;
  created_at: string;
  /** "you", or the name of whoever in leadership made the call */
  by: string | null;
}
