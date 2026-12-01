import type {
  OHLCBar,
  PatternMatch,
  BacktestResult,
  QuoteFeed,
  QuoteSelection,
} from '@/types';

// In dev mode (npm run dev), NEXT_PUBLIC_API_URL points to the separate
// FastAPI backend process (e.g. http://localhost:8001). In production /
// static-export mode (vibe-trade serve), the frontend and API are served
// from the SAME origin, so we use '' (relative URLs like /skills, /chat).
const BASE_URL = process.env.NEXT_PUBLIC_API_URL || '';
let accessToken = "";

export async function unlockPrivateApi(token: string): Promise<void> {
  await request("/api/session", { headers: { Authorization: `Bearer ${token}` } });
  accessToken = token;
}

export function hasPrivateApiAccess(): boolean {
  return Boolean(accessToken);
}

export function lockPrivateApi(): void {
  accessToken = "";
}

async function request<T>(
  endpoint: string,
  options?: RequestInit
): Promise<T> {
  const headers = new Headers(options?.headers);
  if (options?.body && !headers.has("Content-Type")) headers.set("Content-Type", "application/json");
  if (accessToken && !headers.has("Authorization")) headers.set("Authorization", `Bearer ${accessToken}`);
  if (headers.has("Authorization") && typeof window !== "undefined") {
    const url = new URL(`${BASE_URL}${endpoint}`, window.location.href);
    if (url.protocol !== "https:" && !(url.protocol === "http:"
        && ["localhost", "127.0.0.1", "[::1]"].includes(url.hostname))) {
      throw new Error("Use HTTPS to unlock a remote API. Local development may use loopback HTTP.");
    }
  }
  const res = await fetch(`${BASE_URL}${endpoint}`, {
    ...options,
    headers,
    credentials: "omit",
    redirect: "error",
  });

  if (!res.ok) {
    // Backend uses HTTPException(detail=...). For the debate endpoint the
    // detail is a structured object { error, message, events? }; for older
    // endpoints it's a plain string. Try to parse JSON first so the user
    // gets the friendly `message` plus any accumulated events, and fall
    // back to the raw text if parsing fails.
    const raw = await res.text();
    let friendly = raw;
    let events: unknown[] | undefined;
    try {
      const parsed = JSON.parse(raw) as { detail?: unknown };
      const detail = parsed.detail;
      if (typeof detail === "string") {
        friendly = detail;
      } else if (detail && typeof detail === "object") {
        const d = detail as { message?: unknown; error?: unknown; events?: unknown };
        friendly = String(d.message || d.error || raw);
        if (Array.isArray(d.events)) events = d.events;
      }
    } catch {
      // not JSON — keep raw text
    }
    if (res.status === 401) {
      lockPrivateApi();
      if (typeof window !== "undefined") window.dispatchEvent(new Event("mimir-api-locked"));
    }
    const err = new Error(`API error ${res.status}: ${friendly}`);
    if (events) (err as Error & { events?: unknown[] }).events = events;
    (err as Error & { status?: number }).status = res.status;
    throw err;
  }

  return res.json();
}

// Sync dataset to backend (lazy — only when pattern/backtest features need it)
export async function syncDatasetToBackend(
  datasetId: string,
  rawData: OHLCBar[],
  metadata: { rows: number; startDate: string; endDate: string; filename: string; quoteData?: QuoteSelection }
): Promise<void> {
  await request('/sync-dataset', {
    method: 'POST',
    body: JSON.stringify({ dataset_id: datasetId, data: rawData, metadata }),
  });
}

// ─── Skill system ──────────────────────────────────────────────────────────

/**
 * A tool call emitted by a skill handler. The frontend tool registry
 * (`apps/web/src/lib/toolRegistry.ts`) executes these in order, enforcing
 * the skill's declared tool allowlist.
 */
export interface ToolCall {
  tool: string;
  value?: unknown;
  target?: string;
  data?: unknown;
}

export interface SkillMetadata {
  id: string;
  name: string;
  tagline: string;
  description: string;
  version: string;
  author: string;
  category: string;
  icon: string;
  color: string;
  tools: string[];
  output_tabs: { id: string; label: string; component: string }[];
  store_slots: string[];
  input_hints: { placeholder: string; supports_fingerprint: boolean };
}

/**
 * Fetch all skills registered by the backend SkillRegistry.
 * The frontend uses this to render the skill chip row + bottom-panel tabs
 * entirely from server metadata — no hard-coded skill lists on either side.
 */
export async function listSkills(): Promise<SkillMetadata[]> {
  return request('/skills');
}

export interface ToolDef {
  id: string;
  name: string;
  category: string;
  description: string;
  input_schema: Record<string, unknown>;
  arg_style: "value" | "object";
}

/**
 * Fetch the full tool catalog. Skills declare tool ids from this catalog in
 * their SKILL.md; the frontend tool registry uses the catalog as a lookup
 * for display names and argument shapes.
 */
export async function listTools(): Promise<ToolDef[]> {
  return request('/tools');
}

// ─── Planner ──────────────────────────────────────────────────────────────

export interface PlanStep {
  skill: string;
  message: string;
  rationale: string;
  context: Record<string, unknown>;
}

export interface PlanResult {
  steps: PlanStep[];
  is_multi_step: boolean;
}

/**
 * Ask the backend to decompose a message into an execution plan WITHOUT
 * running it. The frontend uses the returned plan to orchestrate execution
 * step-by-step, capturing real script results between steps.
 *
 * @param availableSkills — if provided and non-empty, restricts the planner
 *   to ONLY these skill ids. Honors the user's explicit chip selection so
 *   the planner can't emit steps for skills the user deselected.
 */
export async function getPlan(
  message: string,
  context?: Record<string, unknown>,
  availableSkills?: string[],
): Promise<PlanResult> {
  return request('/plan', {
    method: 'POST',
    body: JSON.stringify({
      message,
      context: context || {},
      available_skills: availableSkills || [],
    }),
  });
}

// ─── Market data fetching ─────────────────────────────────────────────────

export function listQuoteFeeds(): Promise<QuoteFeed[]> {
  return request("/market-data/datasets");
}

export function loadQuoteBars(id: string, timeframe: string, session: string): Promise<{
  dataset: QuoteFeed;
  timeframe: string;
  session: string;
  bars: OHLCBar[];
  warnings: string[];
}> {
  const query = new URLSearchParams({ timeframe, session });
  return request(`/market-data/datasets/${encodeURIComponent(id)}/bars?${query}`);
}

export interface FetchedDataset {
  symbol: string;
  source: string;       // e.g. "yfinance" or "ccxt:binance"
  interval: string;     // native timeframe ("1h", "1d", ...)
  bars: OHLCBar[];
  metadata: {
    rows: number;
    startDate: string;
    endDate: string;
    symbol: string;
    nativeTimeframe: string;
    quoteData?: QuoteSelection;
  };
}

export interface FetchMarketDataParams {
  symbol: string;
  source?: 'auto' | 'offline' | 'yfinance' | 'ccxt';
  interval?: string;     // 1m, 5m, 15m, 30m, 1h, 4h, 1d, 1w, 1mo
  limit?: number;        // approximate bar count (max 5000)
  exchange?: string;     // ccxt exchange (binance, coinbase, kraken, okx, ...)
}

/**
 * Fetch historical OHLCV bars from yfinance (stocks/ETFs) or ccxt (crypto).
 * No API key required — both providers serve public data freely. Auto-detects
 * the right provider from the symbol shape if `source === 'auto'`.
 */
export async function fetchMarketData(params: FetchMarketDataParams): Promise<FetchedDataset> {
  return request('/fetch-data', {
    method: 'POST',
    body: JSON.stringify({
      symbol: params.symbol,
      source: params.source || 'auto',
      interval: params.interval || '1d',
      limit: params.limit ?? 1000,
      exchange: params.exchange || 'binance',
    }),
  });
}

// ─── Chat ──────────────────────────────────────────────────────────────────

export interface ChatResponse {
  reply: string;
  script?: string | null;
  script_type?: "pattern" | "indicator" | "strategy" | null;
  data?: Record<string, unknown> | null;
  tool_calls?: ToolCall[];
}

export async function sendChat(
  message: string,
  mode: string,
  context?: Record<string, unknown>
): Promise<ChatResponse> {
  return request('/chat', {
    method: 'POST',
    body: JSON.stringify({ message, mode, context: context || {} }),
  });
}

// Social simulation debate
export interface DebateEntity {
  id: string;
  name: string;
  role: string;
  background: string;
  bias: string;
  personality: string;
}

export interface DebateMessage {
  id: string;
  round: number;
  entity_id: string;
  entity_name: string;
  entity_role: string;
  content: string;
  sentiment: number;
  price_prediction?: number | null;
  agreed_with: string[];
  disagreed_with: string[];
  is_chart_support: boolean;
}

export interface DebateSummary {
  consensus_direction: string;
  confidence: number;
  key_arguments: string[];
  dissenting_views: string[];
  price_targets: { low: number; mid: number; high: number };
  risk_factors: string[];
  recommendation: Record<string, unknown>;
}

export interface DebateResult {
  debate_id: string;
  asset_info: { asset_class: string; asset_name: string; description: string; price_drivers: string[] };
  entities: DebateEntity[];
  thread: DebateMessage[];
  total_rounds: number;
  summary: DebateSummary;
  bars_analyzed: number;
  symbol: string;
}

export async function runSimulationDebate(
  datasetId: string,
  barsCount: number = 100,
  context: string = '',
): Promise<DebateResult> {
  return request('/debate', {
    method: 'POST',
    body: JSON.stringify({ dataset_id: datasetId, bars_count: barsCount, context }),
  });
}

// ─── Error Handler Agent — fix a broken pattern/strategy script ──────────
//
// Called automatically when the Web Worker throws while running a
// generated script. The backend ErrorHandlerAgent diagnoses the error
// + returns a fixed version; the caller re-runs with the fix and
// shows the outcome in the trace UI.
//
// Response shape: `fixed_script` is empty and `error` is non-null
// when the fixer itself failed (LLM unavailable, parse error, etc.).
// Callers should check `error` before using `fixed_script`.

export interface FixScriptResponse {
  fixed_script: string;
  explanation: string;
  confidence: number;
  changes: string[];
  error: string | null;
}

export async function fixScript(params: {
  script: string;
  error: string;
  intent?: string;
  script_type?: 'pattern' | 'strategy' | 'indicator';
}): Promise<FixScriptResponse> {
  return request<FixScriptResponse>('/fix-script', {
    method: 'POST',
    body: JSON.stringify({
      script: params.script,
      error: params.error,
      intent: params.intent || '',
      script_type: params.script_type || 'pattern',
    }),
  });
}

// ─── Agent Interview ───────────────────────────────────────────────────

export interface InterviewRequest {
  agent_id: string;
  agent_name: string;
  agent_role: string;
  agent_background?: string;
  agent_bias?: string;
  agent_personality?: string;
  asset_name?: string;
  asset_class?: string;
  previous_positions?: string[];
  question: string;
  interview_history?: Array<{ role: string; content: string }>;
}

export interface InterviewResponse {
  agent_id: string;
  response: string;
  sentiment: number;
}

/** Ask a debate agent a follow-up question after the debate completes. */
export async function interviewAgent(params: InterviewRequest): Promise<InterviewResponse> {
  return request('/interview', {
    method: 'POST',
    body: JSON.stringify(params),
  });
}

// Check if LLM is available
export async function getChatStatus(): Promise<{ llm_available: boolean; mode: string }> {
  return request('/chat/status');
}

// Generate pattern detection code from description
export async function generatePattern(
  description: string,
  datasetId?: string
): Promise<{ code: string; explanation: string }> {
  return request('/generate-pattern', {
    method: 'POST',
    body: JSON.stringify({ hypothesis: description, dataset_id: datasetId }),
  });
}

// Run pattern detection on dataset
export async function runPattern(
  code: string,
  datasetId: string
): Promise<{ matches: PatternMatch[] }> {
  return request('/run-pattern', {
    method: 'POST',
    body: JSON.stringify({ script: code, dataset_id: datasetId }),
  });
}

// Generate trading strategy from description
export async function generateStrategy(
  description: string,
  datasetId?: string
): Promise<{ code: string; explanation: string }> {
  return request('/generate-strategy', {
    method: 'POST',
    body: JSON.stringify({ pattern_script: description, intent: description, dataset_id: datasetId }),
  });
}

// Run backtest
export async function runBacktest(
  strategyCode: string,
  datasetId: string,
  params?: Record<string, unknown>
): Promise<BacktestResult> {
  return request('/run-backtest', {
    method: 'POST',
    body: JSON.stringify({
      strategy: { script: strategyCode },
      dataset_id: datasetId,
      params,
    }),
  });
}

// Analyze dataset
export async function analyze(
  datasetId: string,
  analyses: string[]
): Promise<{ dataset_id: string; results: Record<string, unknown> }> {
  return request('/analyze', {
    method: 'POST',
    body: JSON.stringify({ dataset_id: datasetId, analyses }),
  });
}

export interface ResearchResult {
  result_sha256: string;
  manifest: { profile: { name: string; account_currency: string }; strategy: { name: string } };
  data: { source: string; venue: string; synthetic: boolean; missing_minute_buckets: number };
  metrics: Record<string, string | number | null>;
  equity: { ts_us: number; equity: string; drawdown: string }[];
  trades: { position_id: string; side: string; status: string; opened_at_us: number;
    net_booked_pnl: string; r_multiple: string | null }[];
  ledger: unknown[];
  skips: { reason: string }[];
}

export function listResearchPresets(): Promise<{
  strategies: { name: string }[];
  profiles: string[];
}> {
  return request("/research/presets");
}

export function runCanonicalResearch(input: object): Promise<ResearchResult> {
  return request("/research/run", { method: "POST", body: JSON.stringify(input) });
}

export interface OptimizationState {
  experiment_id: string;
  status: "running" | "paused" | "complete";
  completed_jobs: number;
  selection_jobs: number;
  result_sha256?: string;
  manifest: {
    data: { synthetic: boolean; venue: string };
    budget: { max_evaluations: number; max_quote_visits: number };
    spec: { dimensions: { path: string }[]; research: { strategy: { name: string }; snapshot_sha256: string } };
    candidates: { key?: string; coordinates: number[]; parameters: Record<string, string>; rejected?: string; strategy?: object }[];
    holdout: [number, number];
  };
  result?: {
    attempted_configurations: number;
    selection_bias: string;
    selection: {
      finalist: string | null;
      isolated_optimum: boolean | null;
      comparison: {
        key: string; parameters: Record<string, string>; score: string; stability: string; eligible: boolean;
      }[];
    };
    out_of_sample: {
      finalist_last_test_passed: boolean | null;
      rejections: string[];
      pass_fraction: string;
      folds: { fold: number; train_expectancy: string | null; validation_expectancy: string | null;
        test_expectancy: string | null; rejections: string[] }[];
    };
    history: { task: { fold: number; phase: string }; result: { error?: string;
      metrics?: { expectancy: string | null; closed_trades: number; max_drawdown_fraction: string };
      regimes?: Record<string, { closed_trades: number; net_booked_pnl: string }> } }[];
  };
  holdout?: { rejections: string[]; result: { error?: string; metrics?: Record<string, string | number | null> } };
}

export function startOptimization(plan: object): Promise<OptimizationState> {
  return request("/optimization/start", { method: "POST", body: JSON.stringify(plan) });
}

export function optimizationAction(action: "step" | "pause" | "holdout", id: string): Promise<OptimizationState> {
  return request(`/optimization/${action}`, { method: "POST", body: JSON.stringify({ experiment_id: id }) });
}

export function getOptimization(id: string): Promise<OptimizationState> {
  return request(`/optimization/${encodeURIComponent(id)}`);
}

export function listOptimizations(): Promise<Pick<OptimizationState, "experiment_id" | "status">[]> {
  return request("/optimization/history");
}

export interface RiskProbability {
  probability: number;
  wilson_interval: [number, number];
}

interface RiskDistribution {
  mean: number;
  quantiles: number[];
  min: number;
  max: number;
}

interface RiskHistogram {
  edges: number[];
  counts: number[];
}

export interface RiskScenario {
  name: string;
  account_currency: string;
  feasibility: string;
  terminal_equity: RiskDistribution;
  maximum_drawdown: RiskDistribution;
  terminal_histogram: RiskHistogram;
  drawdown_histogram: RiskHistogram;
  depletion: RiskProbability;
  liquidation: RiskProbability;
  target: RiskProbability | null;
  infeasible: RiskProbability;
  no_execution: RiskProbability;
  exceeds_drawdown: (RiskProbability & { threshold: number })[];
  loss_tail: { value_at_risk: number; expected_shortfall: number };
  losing_streak: RiskDistribution;
  time_underwater: RiskDistribution;
  completed_recovery_duration: RiskDistribution | null;
  fan: { opportunities: number[]; percentiles: number[]; series: number[][] };
}

export interface MonteCarloState {
  simulation_id: string;
  status: "running" | "paused" | "complete" | "failed";
  completed_paths: number;
  error?: string;
  manifest: { spec: { paths: number; method: string }; source: { synthetic: boolean; kind: string; development_rejections?: string[] }; sample_size: number };
  result?: { confidence: string; scenarios: RiskScenario[]; uncertainty: string; limitations: string[] };
  result_sha256?: string;
}

export function startMonteCarlo(plan: object): Promise<MonteCarloState> {
  return request("/monte-carlo/start", { method: "POST", body: JSON.stringify(plan) });
}

export function monteCarloAction(action: "step" | "pause", id: string): Promise<MonteCarloState> {
  return request(`/monte-carlo/${action}`, { method: "POST", body: JSON.stringify({ simulation_id: id }) });
}

export function getMonteCarlo(id: string): Promise<MonteCarloState> {
  return request(`/monte-carlo/${encodeURIComponent(id)}`);
}

export function listMonteCarlo(): Promise<Pick<MonteCarloState, "simulation_id" | "status">[]> {
  return request("/monte-carlo/history");
}

export interface RegisteredStrategy {
  strategy_id: string;
  strategy: { name: string };
  parents: string[];
  history: { event_id: string; previous: string | null; state: string; reason: string; evidence: string | null }[];
}

export interface GovernanceResult {
  evaluation_id: string;
  eligible_pareto_front: string[];
  ranking: {
    strategy_id: string; name: string; eligible: boolean; synthetic: boolean;
    scores: { score: string; components: Record<string, { normalized: string | null; weight_percent: number; contribution: string }> };
    metrics: { geo: string | null; drawdown: string | null; feasibility: string | null };
    gates: { gate: string; observed: string | number | boolean | null; threshold: string | number | boolean; comparison: string; passed: boolean }[];
    returns: { annual: Record<string, { net_return: string | null; observed_days: number }> };
    regimes: Record<string, { closed_trades: number; net_booked_pnl: string }>;
    development_rejections: string[];
  }[];
  portfolio: {
    correlations: { left: string; right: string; observations: number; pearson: string | null; same_snapshot: boolean }[];
    single_strategy: { strategy_id: string; net_pnl: string }[];
    rejection?: string;
    static?: { feasible_in_replay: boolean; execution_feasibility: string | null; rejections: string[];
      folds: { entry_fills: number; shared_margin_rejections: number; peak_gross: string; overlap_quotes: number }[] };
    routing_diagnostic?: { rejections: string[] };
  };
}

export function listRegisteredStrategies(): Promise<RegisteredStrategy[]> {
  return request("/governance/strategies");
}

export function governanceEdit(action: "register" | "transition", body: object): Promise<RegisteredStrategy> {
  return request(`/governance/${action}`, { method: "POST", body: JSON.stringify(body) });
}

export function evaluateGovernance(body: object): Promise<GovernanceResult> {
  return request("/governance/evaluate", { method: "POST", body: JSON.stringify(body) });
}

export function listGovernanceEvaluations(): Promise<string[]> {
  return request("/governance/evaluations");
}

export function getGovernanceEvaluation(id: string): Promise<GovernanceResult> {
  return request(`/governance/evaluations/${encodeURIComponent(id)}`);
}
