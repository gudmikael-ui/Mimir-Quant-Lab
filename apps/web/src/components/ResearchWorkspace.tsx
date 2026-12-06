"use client";

import { useEffect, useRef, useState, type FormEvent } from "react";
import { hasPrivateApiAccess, listQuoteFeeds, listResearchPresets, runCanonicalResearch,
  startOptimization, type ResearchResult, type OptimizationState } from "@/lib/api";
import { GovernancePanel } from "@/components/GovernancePanel";
import { MonteCarloPanel } from "@/components/MonteCarloPanel";
import { OptimizationPanel, defaultOptimizationPlan } from "@/components/OptimizationPanel";
import { seriesPoints } from "@/lib/researchChart";
import type { QuoteFeed } from "@/types";

const field = "block w-full rounded border border-[var(--border)] bg-[var(--surface)] px-2 py-2 text-base";
const button = "min-h-10 rounded border border-[var(--border)] px-3 py-2 text-sm";
const metricLabels: Record<string, string> = {
  net_pnl: "Net marked P&L", gross_marked_pnl: "Gross marked P&L", gross_realized_pnl: "Gross realized P&L",
  net_booked_pnl: "Net booked P&L", max_drawdown: "Maximum drawdown", max_drawdown_fraction: "Maximum drawdown %",
  profit_factor: "Profit factor", expectancy: "Expectancy", win_rate: "Win rate %", sharpe: "Sharpe",
  sortino: "Sortino", mean_r: "Mean R", closed_trades: "Closed trades", wins: "Wins", losses: "Losses",
  break_even_trades: "Break-even trades", daily_return_samples: "Daily return samples",
  max_consecutive_wins: "Longest win streak", max_consecutive_losses: "Longest loss streak",
  time_exposure_fraction: "Time in market %", peak_gross_exposure: "Peak gross exposure",
  commissions: "Commissions", financing: "Financing", total_booked_costs: "Total booked costs",
};

function display(value: string | number | null, percent = false) {
  if (value === null) return "Undefined";
  return (Number(value) * (percent ? 100 : 1)).toLocaleString("en-US", { maximumFractionDigits: 4 }) + (percent ? "%" : "");
}

function ResearchSummary({ result }: { result: ResearchResult }) {
  const [tradePage, setTradePage] = useState(0);
  function download() {
    const file = URL.createObjectURL(new Blob([JSON.stringify(result, null, 2)], { type: "application/json" }));
    const link = document.createElement("a");
    link.href = file;
    link.download = `mimir-research-${result.result_sha256}.json`;
    link.click();
    window.setTimeout(() => URL.revokeObjectURL(file), 1000);
  }

  return (
    <section className="space-y-4" aria-label="Canonical research results">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <div>
          <h2 className="font-semibold">Canonical research results</h2>
          <p className="text-sm">{result.manifest.strategy.name} · {result.manifest.profile.account_currency}</p>
        </div>
        <button className={button} onClick={download}>Export ledger and equity JSON</button>
      </div>
      <p className="rounded border border-amber-500/50 p-2 text-sm">
        {result.data.synthetic ? "Synthetic quote data" : "Operator-imported quote data"} · {result.data.source} / {result.data.venue}
        {" · Fictional broker assumptions"}
      </p>
      {result.data.missing_minute_buckets > 0 && <p className="text-sm text-amber-500">
        {result.data.missing_minute_buckets} missing UTC minute buckets reset indicator warm-up.
      </p>}
      <p className="break-all font-mono text-xs">SHA-256 {result.result_sha256}</p>
      <div className="grid gap-3 sm:grid-cols-2">
        {(["equity", "drawdown"] as const).map((key) => {
          const rows = result.equity.map((mark) => ({ ts_us: mark.ts_us, value: Number(mark[key]) }));
          const label = key === "equity" ? "Equity curve" : "Drawdown";
          return (
            <figure key={key} className="rounded border border-[var(--border)] p-2">
              <figcaption>{label} · {result.manifest.profile.account_currency} · Final {display(rows[rows.length - 1].value)}</figcaption>
              <svg role="img" aria-label={label} viewBox="0 0 600 140" className="w-full">
                <polyline points={seriesPoints(rows)} fill="none" stroke={key === "equity" ? "#3fbfb4" : "#ed947f"} strokeWidth="2.5" />
              </svg>
            </figure>
          );
        })}
      </div>
      <dl className="grid grid-cols-2 gap-2 sm:grid-cols-3">
        {Object.entries(metricLabels).map(([key, label]) => (
          <div key={key} className="rounded border border-[var(--border)] p-2">
            <dt className="text-xs text-[var(--text-secondary)]">{label}</dt>
            <dd className="break-words text-sm tabular-nums">{display(result.metrics[key] ?? null, label.endsWith("%"))}</dd>
          </div>
        ))}
      </dl>
      <h3 className="font-semibold">Trade history</h3>
      {result.trades.length === 0 && <p className="text-sm">No positions filled.</p>}
      {result.skips.length > 0 && <p className="text-sm">{result.skips.length} signals skipped by research risk or warm-up checks. The export includes the reason for each.</p>}
      {result.trades.length > 0 && (
        <>
          <ul className="space-y-2">
            {result.trades.slice(tradePage * 10, (tradePage + 1) * 10).map((trade) => (
              <li key={trade.position_id} className="rounded border border-[var(--border)] p-2 text-sm">
                {trade.position_id} · {trade.side} · {trade.status} · Net booked {display(trade.net_booked_pnl)} · R {display(trade.r_multiple)}
                <time className="block text-xs text-[var(--text-secondary)]">{new Date(trade.opened_at_us / 1000).toISOString()}</time>
              </li>
            ))}
          </ul>
          {result.trades.length > 10 && <div className="flex items-center gap-2 text-sm">
            <button className={button} onClick={() => setTradePage(tradePage - 1)} disabled={tradePage === 0}>Previous</button>
            Page {tradePage + 1} of {Math.ceil(result.trades.length / 10)}
            <button className={button} onClick={() => setTradePage(tradePage + 1)} disabled={(tradePage + 1) * 10 >= result.trades.length}>Next</button>
          </div>}
        </>
      )}
    </section>
  );
}

export function ResearchWorkspace({ close }: { close: () => void }) {
  const dialog = useRef<HTMLDialogElement>(null);
  const [feeds, setFeeds] = useState<QuoteFeed[]>([]);
  const [presets, setPresets] = useState<{ name: string }[]>([]);
  const [profiles, setProfiles] = useState<string[]>([]);
  const [feed, setFeed] = useState<QuoteFeed>();
  const [start, setStart] = useState("");
  const [end, setEnd] = useState("");
  const [preset, setPreset] = useState("");
  const [config, setConfig] = useState("");
  const [mode, setMode] = useState<"backtest" | "optimization" | "monte-carlo" | "governance">("backtest");
  const [plan, setPlan] = useState(defaultOptimizationPlan);
  const [experiment, setExperiment] = useState<OptimizationState>();
  const [result, setResult] = useState<ResearchResult>();
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);

  useEffect(() => {
    dialog.current?.showModal();
    if (!hasPrivateApiAccess()) return;
    let active = true;
    Promise.all([listQuoteFeeds(), listResearchPresets()]).then(([datasets, options]) => {
      if (!active) return;
      setFeeds(datasets);
      setPresets(options.strategies);
      setProfiles(options.profiles);
    }).catch((failure: Error) => { if (active) setError(failure.message); });
    return () => { active = false; };
  }, []);

  async function run(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (!feed) return;
    const fields = new FormData(event.currentTarget);
    setBusy(true);
    setError("");
    setResult(undefined);
    try {
      const research = {
        dataset_id: feed.id, snapshot_sha256: feed.dataset_sha256, start, end,
        initial_balance: fields.get("balance"), profile: fields.get("profile"), strategy: JSON.parse(config),
      };
      if (mode === "optimization") setExperiment(await startOptimization({ ...JSON.parse(plan), research }));
      else setResult(await runCanonicalResearch(research));
    } catch (failure) {
      setError(failure instanceof Error ? failure.message : "Could not run research.");
    } finally {
      setBusy(false);
    }
  }

  return (
    <dialog ref={dialog} onClose={close} aria-labelledby="research-title"
      className="m-auto max-h-[94dvh] w-[min(96vw,56rem)] overflow-y-auto rounded-xl border border-[var(--border)] bg-[var(--bg)] p-4 text-[var(--text-primary)] backdrop:bg-black/65 sm:p-6">
      <div className="flex items-center justify-between gap-3">
        <h1 id="research-title" className="text-lg font-semibold">Canonical strategy research</h1>
        <button type="button" className={button} onClick={() => dialog.current?.close()}>Close research</button>
      </div>
      <p className="mt-2 text-sm text-[var(--text-secondary)]">Test strategy hypotheses on pinned XAUUSD quotes. This workspace uses the canonical engine. Playground and chart backtests use their existing legacy engines.</p>
      <div className="mt-3 flex flex-wrap gap-2">
        <button type="button" className={button} aria-pressed={mode === "backtest"} onClick={() => setMode("backtest")}>Single backtest</button>
        <button type="button" className={button} aria-pressed={mode === "optimization"} onClick={() => setMode("optimization")}>Walk-forward optimization</button>
        <button type="button" className={button} aria-pressed={mode === "monte-carlo"} onClick={() => setMode("monte-carlo")}>Monte Carlo risk</button>
        <button type="button" className={button} aria-pressed={mode === "governance"} onClick={() => setMode("governance")}>Strategy governance</button>
      </div>
      {!hasPrivateApiAccess() && <p className="mt-4">Close this workspace and unlock the private API to run research.</p>}
      {hasPrivateApiAccess() && mode === "monte-carlo" && <MonteCarloPanel />}
      {hasPrivateApiAccess() && mode === "governance" && <GovernancePanel initialStrategy={config} />}
      {hasPrivateApiAccess() && (mode === "optimization" || mode === "backtest") && (
        <form className="my-4 space-y-3" onSubmit={run}>
          <label className="block text-sm">XAUUSD snapshot
            <select required className={field} value={feed?.id ?? ""} onChange={(event) => {
              const choice = feeds.find((item) => item.id === event.target.value);
              setFeed(choice);
              setStart(choice?.start ?? "");
              setEnd(choice?.end ?? "");
            }}>
              <option value="">Select an imported dataset</option>
              {feeds.map((item) => <option key={item.id} value={item.id}>{item.source} / {item.venue}{item.synthetic ? " · Synthetic" : ""}</option>)}
            </select>
          </label>
          {feed && <p className="break-all text-xs">{feed.quote_count} quotes · {feed.start} – {feed.end} · {feed.dataset_sha256}</p>}
          <div className="grid gap-3 sm:grid-cols-2">
            <label className="text-sm">Start (observed UTC timestamp)<input required className={field} value={start} onChange={(event) => setStart(event.target.value)} /></label>
            <label className="text-sm">End (observed UTC timestamp)<input required className={field} value={end} onChange={(event) => setEnd(event.target.value)} /></label>
            <label className="text-sm">Starting balance<input name="balance" inputMode="decimal" required defaultValue="1000" className={field} /></label>
            <label className="text-sm">Fictional broker profile<select required name="profile" className={field}>
              {profiles.map((name) => <option key={name}>{name}</option>)}
            </select></label>
          </div>
          <label className="block text-sm">Strategy hypothesis
            <select className={field} value={preset} onChange={(event) => {
              setPreset(event.target.value);
              const choice = presets.find((item) => item.name === event.target.value);
              if (choice) setConfig(JSON.stringify(choice, null, 2));
            }}>
              <option value="">Choose a preset or enter custom JSON</option>
              {presets.map(({ name }) => <option key={name}>{name}</option>)}
            </select>
          </label>
          <label className="block text-sm">Strategy configuration (JSON)
            <textarea required className={`${field} font-mono`} rows={8} spellCheck={false} value={config} onChange={(event) => setConfig(event.target.value)} />
          </label>
          {mode === "optimization" && (
            <label className="block text-sm">Optimization plan (JSON)
              <textarea required className={`${field} font-mono`} rows={10} spellCheck={false}
                value={plan} onChange={(event) => setPlan(event.target.value)} />
            </label>
          )}
          <button className={`${button} bg-[var(--surface)] font-semibold`} disabled={busy || !feed || !profiles.length}>
            {mode === "optimization" ? (busy ? "Creating experiment…" : "Create optimization experiment")
              : (busy ? "Running backtest…" : "Run canonical backtest")}
          </button>
        </form>
      )}
      {error && <p role="alert" className="my-3 max-h-36 overflow-y-auto break-words text-sm text-red-400">{error}</p>}
      {mode === "backtest" && result && <ResearchSummary key={result.result_sha256} result={result} />}
      {mode === "optimization" && hasPrivateApiAccess() &&
        <OptimizationPanel key={experiment?.experiment_id ?? "history"} initial={experiment} />}
    </dialog>
  );
}
