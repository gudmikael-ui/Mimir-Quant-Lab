"use client";

import { useEffect, useState, type FormEvent } from "react";
import { evaluateGovernance, getGovernanceEvaluation, getOptimization, governanceEdit, listGovernanceEvaluations,
  listMonteCarlo, listOptimizations, listRegisteredStrategies, type GovernanceResult, type RegisteredStrategy } from "@/lib/api";

const input = "block min-h-10 w-full rounded border border-[var(--border)] bg-[var(--surface)] px-2 py-2 text-base";
const button = "min-h-10 rounded border border-[var(--border)] px-3 py-2 text-sm";
const box = "space-y-2 rounded border border-[var(--border)] p-3";
const table = "w-full text-left text-xs [&_td]:p-2 [&_th]:p-2";
const title = (value: string) => value.replaceAll("_", " ");
const stateTransitions: Record<string, string[]> = {
  discovered: ["candidate", "archived"],
  candidate: ["under_research", "rejected", "archived"],
  under_research: ["validated_for_paper_testing", "rejected", "suspended", "archived"],
  rejected: ["under_research", "archived"],
  validated_for_paper_testing: ["paper_testing", "suspended", "archived"],
  paper_testing: ["suspended", "archived"],
  suspended: ["under_research", "archived"],
  archived: [],
};

type Member = { strategy: string; experiment: string; monteCarlo: string; scenario: string; share: string; risk: string };
const blank = (): Member => ({ strategy: "", experiment: "", monteCarlo: "", scenario: "", share: "0", risk: "1" });
const value = (amount: unknown) => amount === null || amount === undefined ? "Unavailable" : String(amount);
const format = (amount: string | null, fraction = false) => amount === null ? "Unavailable"
  : Number(Number(amount) * (fraction ? 100 : 1)).toLocaleString("en-US", { maximumFractionDigits: 4 }) + (fraction ? "%" : "");

function Results({ report }: { report: GovernanceResult }) {
  const names = new Map(report.ranking.map((row) => [row.strategy_id, row.name]));
  const portfolio = report.portfolio;
  function download() {
    const link = document.createElement("a");
    const url = URL.createObjectURL(new Blob([JSON.stringify(report, null, 2)], { type: "application/json" }));
    link.href = url;
    link.download = `mimir-governance-${report.evaluation_id}.json`;
    document.body.appendChild(link);
    link.click();
    link.remove();
    window.setTimeout(() => URL.revokeObjectURL(url), 1000);
  }

  return <section aria-label="Strategy leaderboard" className="space-y-3">
    <div className="flex flex-wrap items-center justify-between gap-2">
      <h2 className="font-semibold">Strategy leaderboard</h2>
      <button type="button" className={button} onClick={download}>Export governance JSON</button>
    </div>
    {report.ranking.some((row) => row.synthetic) &&
      <p className={`${box} border-amber-500/50 text-sm`}>Synthetic data · Diagnostic scores only. Paper validation is blocked.</p>}
    <div className="overflow-x-auto"><table className={table}>
      <thead><tr><th>Strategy</th><th>Eligibility</th><th>Score</th><th>Geometric daily</th><th>Drawdown</th></tr></thead>
      <tbody>{report.ranking.map((row) => <tr key={row.strategy_id} className="border-t border-[var(--border)]">
        <th scope="row">{row.name}</th><td>{row.eligible ? "Eligible" : "Blocked"}</td><td>{format(row.scores.score)}</td>
        <td>{format(row.metrics.geo, true)}</td><td>{format(row.metrics.drawdown, true)}</td>
      </tr>)}</tbody>
    </table></div>
    <p className="text-sm">Eligible Pareto front · {report.eligible_pareto_front.map((id) => names.get(id)).join(", ") || "None"}</p>
    {report.ranking.map((row) => <details key={row.strategy_id} className={box}>
      <summary className="cursor-pointer">{row.name} · Eligibility and scoring breakdown</summary>
      <dl className="text-sm">
        {row.gates.map((gate) => <div key={gate.gate} className="my-2">
          <dt>{gate.passed ? "Pass" : "Block"} · {title(gate.gate)}</dt>
          <dd>{value(gate.observed)} {gate.comparison} {value(gate.threshold)}</dd>
        </div>)}
      </dl>
      <div className="overflow-x-auto"><table className={table}>
        <thead><tr><th>Dimension</th><th>Normalized</th><th>Weight</th><th>Points</th></tr></thead>
        <tbody>{Object.entries(row.scores.components).map(([name, item]) => <tr key={name}>
          <th scope="row">{title(name)}</th><td>{format(item.normalized)}</td><td>{item.weight_percent}%</td>
          <td>{format(item.contribution)}</td>
        </tr>)}</tbody>
      </table></div>
      <p className="text-xs">Net annual observations · {Object.entries(row.returns.annual).map(([year, item]) =>
        `${year} ${format(item.net_return, true)} (${item.observed_days} days)`).join(" · ") || "None"}</p>
      <p className="text-xs">Regimes · {Object.entries(row.regimes).map(([regime, item]) =>
        `${regime}: ${item.closed_trades} trades, net ${format(item.net_booked_pnl)}`).join(" · ") || "None"}</p>
      {row.development_rejections.length > 0 && <p className="text-xs">Development rejections · {row.development_rejections.map(title).join(", ")}</p>}
    </details>)}
    <section aria-label="Portfolio analysis" className={box}>
      <h3 className="font-semibold">Portfolio analysis</h3>
      <p className="text-sm">One XAUUSD instrument. Sleeve orders are planned independently and filled through shared canonical margin.</p>
      {portfolio.rejection && <p className="text-sm">{title(portfolio.rejection)}</p>}
      {portfolio.correlations.map((pair) => <p className="text-sm" key={pair.left + pair.right}>
        {names.get(pair.left)} / {names.get(pair.right)} · Correlation {format(pair.pearson)} · {pair.observations} aligned UTC days
        {!pair.same_snapshot && " · Different quote snapshots"}
      </p>)}
      <p className="text-sm">Single-strategy fold P&amp;L · {portfolio.single_strategy.map((item) =>
        `${names.get(item.strategy_id)} ${format(item.net_pnl)}`).join(" · ")}</p>
      {portfolio.static && <>
        <p className="text-sm">Joint feasibility {format(portfolio.static.execution_feasibility, true)} · {portfolio.static.feasible_in_replay ? "Feasible in replay" : "Infeasible"}</p>
        <ul className="text-xs">{portfolio.static.folds.map((fold, index) => <li key={index}>
          Fold {index + 1} · {fold.entry_fills} entries · {fold.shared_margin_rejections} margin/exposure rejections ·
          Peak gross {format(fold.peak_gross)} · {fold.overlap_quotes} overlapping quotes
        </li>)}</ul>
        {portfolio.static.rejections.map((reason) => <p className="text-xs text-amber-400" key={reason}>{title(reason)}</p>)}
      </>}
      {portfolio.routing_diagnostic && <p className="text-sm">Routing policy is diagnostic and requires independent approval.</p>}
    </section>
  </section>;
}

export function GovernancePanel({ initialStrategy }: { initialStrategy: string }) {
  const [strategies, setStrategies] = useState<RegisteredStrategy[]>([]);
  const [experiments, setExperiments] = useState<Awaited<ReturnType<typeof listOptimizations>>>([]);
  const [simulations, setSimulations] = useState<Awaited<ReturnType<typeof listMonteCarlo>>>([]);
  const [runs, setRuns] = useState<string[]>([]);
  const [memberRows, setMemberRows] = useState<Member[]>([blank()]);
  const [profile, setProfile] = useState("balanced");
  const [strategyText, setStrategyText] = useState(initialStrategy);
  const [selected, setSelected] = useState("");
  const [report, setReport] = useState<GovernanceResult>();
  const [error, setError] = useState("");
  const [notice, setNotice] = useState("");
  const [busy, setBusy] = useState(false);

  useEffect(() => {
    Promise.all([listRegisteredStrategies(), listOptimizations(), listMonteCarlo(), listGovernanceEvaluations()])
      .then(([assets, tests, risks, results]) => {
        setStrategies(assets);
        setExperiments(tests.filter((item) => item.status === "complete"));
        setSimulations(risks.filter((item) => item.status === "complete"));
        setRuns(results);
      }).catch((failure: Error) => setError(failure.message));
  }, []);

  const asset = strategies.find((item) => item.strategy_id === selected);
  const last = asset?.history.at(-1);

  async function perform(action: () => Promise<void>) {
    setBusy(true);
    setError("");
    setNotice("");
    try { await action(); }
    catch (failure) { setError(failure instanceof Error ? failure.message : "Governance request failed."); }
    finally { setBusy(false); }
  }

  function update(index: number, key: keyof Member, newValue: string) {
    setMemberRows((rows) => rows.map((row, i) => i === index ? { ...row, [key]: newValue } : row));
  }

  function registryForm(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const form = new FormData(event.currentTarget);
    void perform(async () => {
      const parent = String(form.get("parent") || "");
      const item = await governanceEdit("register", { strategy: JSON.parse(strategyText), note: form.get("note"),
        parents: parent ? [parent] : [] });
      setStrategies(await listRegisteredStrategies());
      setSelected(item.strategy_id);
      setNotice("Strategy registered");
    });
  }

  function lifecycleForm(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (!asset || !last) return;
    const form = new FormData(event.currentTarget);
    void perform(async () => {
      await governanceEdit("transition", { strategy_id: asset.strategy_id, expected_event: last.event_id,
        state: form.get("state"), reason: form.get("reason"), evidence: form.get("evidence") || null });
      setStrategies(await listRegisteredStrategies());
      setNotice("Lifecycle decision recorded");
    });
  }

  function evaluate(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const form = new FormData(event.currentTarget);
    void perform(async () => {
      const scoring = profile === "custom" ? { profile, weights: JSON.parse(String(form.get("weights"))) } : { profile };
      const gates = JSON.parse(String(form.get("gates") || "{}"));
      const policyText = String(form.get("policy") || "").trim();
      const result = await evaluateGovernance({
        balance: form.get("balance"), profile: form.get("broker"), scoring, gates,
        candidates: memberRows.map((row) => ({ strategy_id: row.strategy, experiment_id: row.experiment,
          simulation_id: row.monteCarlo || null, scenario: row.scenario || null })),
        allocations: memberRows.filter((row) => Number(row.share) > 0).map((row) => ({
          strategy_id: row.strategy, capital_weight: row.share, risk_multiplier: row.risk,
        })),
        policy: policyText ? JSON.parse(policyText) : null,
      });
      setReport(result);
      setRuns(await listGovernanceEvaluations());
    });
  }

  return <section aria-label="Portfolio governance workspace" className="my-4 space-y-4">
    <p className={`${box} border-amber-500/50 text-sm`}>Research only · Fictional broker assumptions. Eligibility gates are independent of weighted scores.</p>
    <details className={box}>
      <summary className="cursor-pointer font-semibold">Strategy registry</summary>
      <label className="text-sm">Load exact strategy from completed experiment
        <select className={input} defaultValue="" onChange={(event) => {
          const id = event.target.value;
          if (id) void perform(async () => {
            const run = await getOptimization(id);
            const finalist = run.result?.selection.finalist;
            const item = run.manifest.candidates.find((candidate) => candidate.key === finalist);
            if (!item?.strategy) throw new Error("The experiment has no development finalist.");
            setStrategyText(JSON.stringify(item.strategy, null, 2));
          });
        }}>
          <option value="">Choose an experiment</option>
          {experiments.map((item) => <option value={item.experiment_id} key={item.experiment_id}>{item.experiment_id.slice(0, 14)}</option>)}
        </select>
      </label>
      <form className="space-y-2" onSubmit={registryForm}>
        <label className="block text-sm">Registered strategy JSON
          <textarea className={`${input} font-mono`} rows={5} value={strategyText} required onChange={(event) => setStrategyText(event.target.value)} />
        </label>
        <label className="block text-sm">Parent strategy (optional)<select name="parent" className={input}>
          <option value="">None</option>
          {strategies.map((item) => <option key={item.strategy_id} value={item.strategy_id}>{item.strategy.name}</option>)}
        </select></label>
        <label className="block text-sm">Registration reason<input name="note" required className={input} maxLength={250} /></label>
        <button className={button} disabled={busy}>Register strategy</button>
      </form>
    </details>
    <details className={box}>
      <summary className="cursor-pointer font-semibold">Strategy lifecycle</summary>
      <label className="block text-sm">Lifecycle strategy<select className={input} value={selected} onChange={(event) => setSelected(event.target.value)}>
        <option value="">Choose a registered strategy</option>
        {strategies.map((item) => <option key={item.strategy_id} value={item.strategy_id}>{item.strategy.name} · {item.strategy_id.slice(0, 8)}</option>)}
      </select></label>
      {last && <ol className="list-inside list-disc text-xs">{asset?.history.map((item) =>
        <li key={item.event_id}>{title(item.state)} · {item.reason}{item.evidence && ` · Evidence ${item.evidence.slice(0, 12)}`}</li>)}</ol>}
      {last && stateTransitions[last.state]?.length > 0 && <form className="space-y-2" onSubmit={lifecycleForm} key={last.event_id}>
        <label className="block text-sm">Next lifecycle state<select name="state" className={input}>
          {stateTransitions[last.state].map((item) => <option key={item} value={item}>{title(item)}</option>)}
        </select></label>
        <label className="block text-sm">Evidence evaluation (optional)<select name="evidence" className={input}>
          <option value="">None</option>{runs.map((id) => <option key={id} value={id}>{id.slice(0, 14)}</option>)}
        </select></label>
        <label className="block text-sm">Lifecycle reason<input name="reason" required maxLength={250} className={input} /></label>
        <button className={button} disabled={busy}>Record lifecycle decision</button>
      </form>}
    </details>
    <form className="space-y-3" onSubmit={evaluate}>
      <div className="grid gap-2 sm:grid-cols-3">
        <label className="text-sm">Scoring profile<select value={profile} className={input} onChange={(event) => setProfile(event.target.value)}>
          <option value="balanced">Balanced</option><option value="conservative">Conservative</option>
          <option value="aggressive">Aggressive</option><option value="custom">Custom</option>
        </select></label>
        <label className="text-sm">Governance balance<input name="balance" className={input} defaultValue="1000" required inputMode="decimal" list="governance-balances" /></label>
        <datalist id="governance-balances">{[10, 50, 100, 500, 1000].map((amount) => <option key={amount} value={amount} />)}</datalist>
        <label className="text-sm">Research broker<select className={input} name="broker">
          <option>fictional-micro-usd</option><option>fictional-standard-usd</option>
        </select></label>
      </div>
      {profile === "custom" && <label className="block text-sm">Custom weights (JSON)
        <textarea name="weights" className={`${input} font-mono`} rows={6} required defaultValue={JSON.stringify({
          capital_protection: 35, net_returns: 25, consistency: 20, market_adaptability: 10, execution_feasibility: 10,
        }, null, 2)} />
      </label>}
      {memberRows.map((row, index) => <fieldset key={index} className={box}>
        <legend className="px-1 text-sm">Strategy {index + 1}</legend>
        <label className="block text-sm">Registered strategy
          <select value={row.strategy} onChange={(event) => update(index, "strategy", event.target.value)} className={input} required>
            <option value="">Choose a strategy</option>
            {strategies.map((item) => <option key={item.strategy_id} value={item.strategy_id}>{item.strategy.name} · {item.strategy_id.slice(0, 8)}</option>)}
          </select></label>
        <label className="block text-sm">Fold-test experiment
          <select value={row.experiment} onChange={(event) => update(index, "experiment", event.target.value)} className={input} required>
            <option value="">Choose a completed experiment</option>
            {experiments.map((item) => <option value={item.experiment_id} key={item.experiment_id}>{item.experiment_id.slice(0, 14)}</option>)}
          </select></label>
        <div className="grid gap-2 sm:grid-cols-2">
          <label className="text-sm">Monte Carlo evidence<select value={row.monteCarlo} onChange={(event) => update(index, "monteCarlo", event.target.value)} className={input}>
            <option value="">None</option>{simulations.map((item) => <option value={item.simulation_id} key={item.simulation_id}>{item.simulation_id.slice(0, 14)}</option>)}
          </select></label>
          <label className="text-sm">Baseline risk scenario<input value={row.scenario} onChange={(event) => update(index, "scenario", event.target.value)}
            disabled={!row.monteCarlo} required={!!row.monteCarlo} className={input} /></label>
          <label className="text-sm">Capital fraction (0–1)<input className={input} value={row.share} inputMode="decimal"
            onChange={(event) => update(index, "share", event.target.value)} /></label>
          <label className="text-sm">Risk multiplier (0–1)<input className={input} value={row.risk} inputMode="decimal"
            onChange={(event) => update(index, "risk", event.target.value)} /></label>
        </div>
        {memberRows.length > 1 && <button type="button" className={button}
          onClick={() => setMemberRows((rows) => rows.filter((_, at) => at !== index))}>Remove strategy {index + 1}</button>}
      </fieldset>)}
      <button type="button" className={button} disabled={memberRows.length >= 6} onClick={() => setMemberRows([...memberRows, blank()])}>Add strategy</button>
      <details className={box}><summary className="cursor-pointer text-sm">Gate thresholds and routing policy</summary>
        <label className="block text-sm">Risk gates (JSON)<textarea name="gates" className={`${input} font-mono`} defaultValue="{}" rows={4} /></label>
        <label className="block text-sm">Predeclared routing policy (optional JSON)<textarea name="policy" className={`${input} font-mono`} rows={4} /></label>
      </details>
      <button className={button} disabled={busy}>{busy ? "Working…" : "Evaluate strategies"}</button>
    </form>
    <label className="block text-sm">Saved governance evaluations<select className={input} defaultValue="" onChange={(event) => {
      const id = event.target.value;
      if (id) void perform(async () => setReport(await getGovernanceEvaluation(id)));
    }}>
      <option value="">Choose an evaluation</option>{runs.map((id) => <option key={id} value={id}>{id.slice(0, 14)}</option>)}
    </select></label>
    {error && <p role="alert" className="break-words text-sm text-red-400">{error}</p>}
    {notice && <p role="status">{notice}</p>}
    {report && <Results report={report} />}
  </section>;
}
