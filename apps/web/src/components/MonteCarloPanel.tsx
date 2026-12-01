"use client";

import { useEffect, useRef, useState, type FormEvent } from "react";
import { getMonteCarlo, listMonteCarlo, listOptimizations, monteCarloAction, startMonteCarlo,
  type MonteCarloState, type RiskProbability, type RiskScenario } from "@/lib/api";

const input = "block min-h-10 w-full rounded border border-[var(--border)] bg-[var(--surface)] px-2 py-1 text-base";
const button = "min-h-10 rounded border border-[var(--border)] px-3 py-2 text-sm";
const number = (value: number) => value.toLocaleString("en-US", { maximumFractionDigits: 3 });
const percent = (value: number) => `${number(value * 100)}%`;
function probability(value: RiskProbability | null) {
  return value ? `${percent(value.probability)} (${value.wilson_interval.map(percent).join("–")})` : "—";
}

function Fan({ fan }: { fan: RiskScenario["fan"] }) {
  const [lowest, , middle, , highest] = fan.series;
  const low = Math.min(...lowest), high = Math.max(...highest);
  const duration = fan.opportunities[fan.opportunities.length - 1] || 1;
  const points = (series: number[]) => series.map((value, index) =>
    `${8 + 584 * fan.opportunities[index] / duration},${high === low ? 70 : 8 + 124 * (high - value) / (high - low)}`);
  function band(lower: number[], upper: number[]) {
    return [...points(lower), ...points(upper).reverse()].join(" ");
  }
  return <figure className="rounded border border-[var(--border)] p-2">
    <figcaption className="text-sm">Equity fan · 5th–95th, 25th–75th and median</figcaption>
    <svg role="img" aria-label="Equity fan with percentile bands" viewBox="0 0 600 140" className="w-full">
      <polygon points={band(lowest, highest)} fill="#2c655e" />
      <polygon points={band(fan.series[1], fan.series[3])} fill="#438e81" />
      <polyline points={points(middle).join(" ")} fill="none" stroke="#e0f9f2" strokeWidth="2" />
    </svg>
    <p className="text-xs">0–{duration} opportunities · Displayed equity {number(low)}–{number(high)}</p>
  </figure>;
}

function Histogram({ label, distribution, format }: {
  label: string; distribution: RiskScenario["terminal_histogram"]; format: (x: number) => string;
}) {
  const peak = Math.max(...distribution.counts);
  const width = 584 / distribution.counts.length;
  return <figure className="rounded border border-[var(--border)] p-2">
    <figcaption className="text-sm">{label}</figcaption>
    <svg role="img" aria-label={label} viewBox="0 0 600 140" className="w-full">
      {distribution.counts.map((value, index) => <rect key={index} x={8 + index * width} y={132 - 124 * value / peak}
        width={Math.max(width - 3, 1)} height={124 * value / peak} fill="#438e81">
        <title>{format(distribution.edges[index])}–{format(distribution.edges[index + 1])} · {value} paths</title>
      </rect>)}
    </svg>
    <p className="text-xs">{format(distribution.edges[0])}–{format(distribution.edges[distribution.edges.length - 1])}</p>
  </figure>;
}

function Results({ result }: { result: NonNullable<MonteCarloState["result"]> }) {
  const [selected, setSelected] = useState(0);
  const scenario = result.scenarios[selected];
  return <section className="space-y-3" aria-label="Monte Carlo risk results">
    <h2 className="font-semibold">Estimated path risk</h2>
    <p className="text-xs">{Number(result.confidence) * 100}% conditional sampling intervals. {result.uncertainty}</p>
    <div className="overflow-x-auto"><table className="w-full text-left text-xs [&_td]:p-2 [&_th]:p-2">
      <thead><tr><th>Scenario</th><th>Median equity</th><th>Depletion</th><th>Liquidation</th><th>Infeasible</th><th>Status</th></tr></thead>
      <tbody>{result.scenarios.map((item) => <tr key={item.name} className="border-t border-[var(--border)]">
        <th scope="row">{item.name}</th><td>{number(item.terminal_equity.quantiles[2])} {item.account_currency}</td>
        <td>{probability(item.depletion)}</td><td>{probability(item.liquidation)}</td>
        <td>{probability(item.infeasible)}</td><td>{item.feasibility.replaceAll("_", " ")}</td>
      </tr>)}</tbody>
    </table></div>
    <label className="block text-sm">Chart scenario
      <select value={selected} className={input} onChange={(event) => setSelected(Number(event.target.value))}>
        {result.scenarios.map((item, index) => <option key={item.name} value={index}>{item.name}</option>)}
      </select>
    </label>
    <Fan fan={scenario.fan} />
    <div className="grid gap-3 sm:grid-cols-2">
      <Histogram label="Terminal equity distribution" distribution={scenario.terminal_histogram} format={number} />
      <Histogram label="Maximum drawdown distribution" distribution={scenario.drawdown_histogram} format={percent} />
    </div>
    <dl className="grid grid-cols-2 gap-2 text-sm">
      <div><dt>Loss VaR · Expected Shortfall</dt>
        <dd>{number(scenario.loss_tail.value_at_risk)} · {number(scenario.loss_tail.expected_shortfall)}</dd></div>
      <div><dt>Capital target reached</dt><dd>{probability(scenario.target)}</dd></div>
      <div><dt>Median longest losing streak</dt><dd>{number(scenario.losing_streak.quantiles[2])}</dd></div>
      <div><dt>Median time underwater</dt><dd>{number(scenario.time_underwater.quantiles[2])} opportunities</dd></div>
      <div><dt>Median completed recovery</dt>
        <dd>{scenario.completed_recovery_duration ? number(scenario.completed_recovery_duration.quantiles[2]) : "—"}</dd></div>
      {scenario.exceeds_drawdown.map((item) => <div key={item.threshold}>
        <dt>Drawdown ≥ {percent(item.threshold)}</dt><dd>{probability(item)}</dd></div>)}
    </dl>
    <details><summary className="cursor-pointer text-sm">Model limitations</summary>
      <ul className="list-inside list-disc text-xs">{result.limitations.map((item) => <li key={item}>{item}</li>)}</ul>
    </details>
  </section>;
}

const demo = { label: "synthetic", samples: Array.from({ length: 40 }, (_, index) => ({
  segment: index < 20 ? "example-1" : "example-2", regime: index < 20 ? "quiet" : "active",
  entry_usd: "100", gross_usd: index % 4 < 2 ? "-2" : "3",
  risk_usd: "2", adverse_usd: index % 4 < 2 ? "2" : "1", spread_usd: "0.1",
  delay_delta_usd: ["-0.1", "-0.2", "-0.3", "-0.4", "-0.5"],
})) };

export function MonteCarloPanel() {
  const [state, setState] = useState<MonteCarloState>();
  const [saved, setSaved] = useState<Awaited<ReturnType<typeof listMonteCarlo>>>([]);
  const [experiments, setExperiments] = useState<Awaited<ReturnType<typeof listOptimizations>>>([]);
  const [source, setSource] = useState("");
  const [sizing, setSizing] = useState("fractional");
  const [error, setError] = useState("");
  const [working, setWorking] = useState(false);
  const [advancing, setAdvancing] = useState(false);
  const stop = useRef(false);
  useEffect(() => {
    stop.current = false;
    Promise.all([listMonteCarlo(), listOptimizations()]).then(([history, choices]) => {
      setSaved(history);
      setExperiments(choices.filter((item) => item.status === "complete"));
    }).catch((failure: Error) => setError(failure.message));
    return () => { stop.current = true; };
  }, []);

  async function create(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const values = new FormData(event.currentTarget);
    const field = (key: string) => String(values.get(key) ?? "");
    setWorking(true);
    setError("");
    try {
      const risks = field("risks").split(",").map((item) => item.trim());
      if (!risks.length || risks.some((risk) => !/^\d+(\.\d{1,6})?$/.test(risk))) {
        throw new Error("Enter decimal risk levels separated by commas.");
      }
      const advanced = JSON.parse(field("advanced"));
      const scenarios = risks.map((risk, index) => ({
        name: sizing === "fractional" ? `risk-${index + 1}-${risk.replace(".", "_")}pct` : `risk-${index + 1}-${risk.replace(".", "_")}`,
        balance: field("balance"), sizing, risk: sizing === "fractional" ? (Number(risk) / 100).toFixed(8) : risk,
        compounding: values.has("compound"), profile: field("profile"), target: field("target") || null,
        stress: advanced.stress ?? {}, depletion_floor: advanced.depletion_floor ?? "0",
      }));
      const { stress: _stress, depletion_floor: _floor, scenarios: extra, ...settings } = advanced;
      void _stress;
      void _floor;
      if (extra && !Array.isArray(extra)) throw new Error("Additional scenarios must be an array.");
      const next = await startMonteCarlo({ ...settings, ...((source === "demo") ? { synthetic: demo } : { experiment_id: source }),
        scenarios: [...scenarios, ...(extra ?? [])], method: field("method"), paths: Number(field("paths")),
        horizon: Number(field("horizon")), seed: Number(field("seed")) });
      setState(next);
      setSaved(await listMonteCarlo());
    } catch (failure) {
      setError(failure instanceof Error ? failure.message : "Could not create simulation.");
    } finally {
      setWorking(false);
    }
  }

  async function advance() {
    if (!state) return;
    let current = state;
    setAdvancing(true);
    setError("");
    stop.current = false;
    try {
      while (!stop.current && (current.status === "paused" || current.status === "running")) {
        current = await monteCarloAction("step", current.simulation_id);
        setState(current);
      }
      if (stop.current && current.status === "running") setState(await monteCarloAction("pause", current.simulation_id));
    } catch (failure) {
      setError(failure instanceof Error ? failure.message : "Could not advance simulation.");
    } finally {
      setAdvancing(false);
    }
  }

  function download() {
    if (!state) return;
    const link = document.createElement("a");
    link.href = URL.createObjectURL(new Blob([JSON.stringify(state, null, 2)], { type: "application/json" }));
    link.download = `mimir-risk-${state.simulation_id}.json`;
    document.body.appendChild(link);
    link.click();
    link.remove();
    setTimeout(() => URL.revokeObjectURL(link.href), 1000);
  }

  return <section aria-label="Monte Carlo workspace" className="my-4 space-y-4">
    <p className="rounded border border-amber-500/50 p-2 text-sm">Ledger approximation · Fictional broker assumptions. Estimates depend on the selected trade sample and scenario.</p>
    <form className="space-y-3" onSubmit={create}>
      <label className="block text-sm">Simulation source
        <select className={input} required value={source} onChange={(event) => setSource(event.target.value)}>
          <option value="">Select out-of-sample fold tests</option>
          {experiments.map((item) => <option key={item.experiment_id} value={item.experiment_id}>{item.experiment_id.slice(0, 14)} · Fold tests</option>)}
          <option value="demo">Explicit synthetic demo</option>
        </select>
      </label>
      {source === "demo" && <p className="text-sm text-amber-400">Synthetic sample · Demonstration only</p>}
      <div className="grid grid-cols-2 gap-2">
        <label className="text-sm">Starting balance<input name="balance" className={input} inputMode="decimal" list="mc-balances" defaultValue="1000" required /></label>
        <datalist id="mc-balances">{[10, 50, 100, 500, 1000].map((amount) => <option key={amount} value={amount} />)}</datalist>
        <label className="text-sm">Capital target<input name="target" className={input} inputMode="decimal" placeholder="Optional" /></label>
        <label className="text-sm">Resampling method<select name="method" className={input}>
          <option value="bootstrap">IID bootstrap</option><option value="permutation">Permutation</option>
          <option value="moving_block">Moving block</option><option value="stationary">Stationary block</option><option value="regime">Regime conditioned</option>
        </select></label>
        <label className="text-sm">Broker profile<select name="profile" className={input}>
          <option>fictional-micro-usd</option><option>fictional-standard-usd</option>
        </select></label>
        <label className="text-sm">Paths<input name="paths" type="number" min="1000" max="100000" defaultValue="1000" required className={input} /></label>
        <label className="text-sm">Trade horizon<input name="horizon" type="number" min="1" max="500" defaultValue="40" required className={input} /></label>
        <label className="text-sm">Seed<input name="seed" type="number" min="0" max="4294967295" defaultValue="7" required className={input} /></label>
        <label className="text-sm">Sizing<select className={input} value={sizing} onChange={(event) => setSizing(event.target.value)}>
          <option value="fractional">Fractional (%)</option><option value="fixed">Fixed monetary</option>
        </select></label>
      </div>
      <label className="block text-sm">Risk levels (comma separated)
        <input key={sizing} name="risks" className={input} defaultValue={sizing === "fractional" ? "0.25, 0.5, 1, 2, 3, 5" : "1"} required />
      </label>
      <label className="flex items-center gap-2 text-sm"><input type="checkbox" name="compound" defaultChecked />Compound fractional sizing</label>
      <details><summary className="cursor-pointer text-sm">Stress, confidence and budget JSON</summary>
        <label className="block text-sm">Advanced risk settings
          <textarea name="advanced" rows={7} className={`${input} font-mono`} spellCheck={false} defaultValue={JSON.stringify({
            block_length: 5, min_trades: 30, drawdowns: ["0.1", "0.25", "0.5"], confidence: "0.95",
            max_steps: 3000000, stress: {}, scenarios: [],
          }, null, 2)} />
        </label>
      </details>
      <button className={button} disabled={working || advancing || !source}>Create risk simulation</button>
    </form>
    <label className="block text-sm">Saved simulations
      <select className={input} value="" disabled={working || advancing} onChange={async (event) => {
        if (!event.target.value) return;
        setError("");
        try { setState(await getMonteCarlo(event.target.value)); }
        catch (failure) { setError(failure instanceof Error ? failure.message : "Could not load simulation."); }
      }}>
        <option value="">Choose a previous simulation</option>
        {saved.map((item) => <option key={item.simulation_id} value={item.simulation_id}>{item.simulation_id.slice(0, 14)} · {item.status}</option>)}
      </select>
    </label>
    {error && <p role="alert" className="break-words text-red-400">{error}</p>}
    {state && <div className="space-y-3">
      <p className="text-sm text-amber-400">{state.manifest.source.synthetic ? "Synthetic data · Research diagnostics only" : "Out-of-sample venue data"} · {state.manifest.sample_size} closed trades</p>
      {!!state.manifest.source.development_rejections?.length &&
        <p className="text-sm text-amber-400">The source experiment failed its development robustness gates.</p>}
      <p className="text-xs">{state.manifest.spec.method === "permutation"
        ? "Sequence risk · fixed trade sample" : "Empirical distribution and sequence uncertainty"}</p>
      <p role="status">{state.completed_paths}/{state.manifest.spec.paths} paths per scenario · {state.status}</p>
      {state.error && <p role="alert" className="text-red-400">{state.error}</p>}
      {(state.status === "running" || state.status === "paused") &&
        <progress aria-label="Simulation progress" className="w-full" value={state.completed_paths} max={state.manifest.spec.paths} />}
      <div className="flex flex-wrap gap-2">
        {(state.status === "running" || state.status === "paused") && (advancing
          ? <button className={button} onClick={() => { stop.current = true; }}>Pause after current batch</button>
          : <button className={button} onClick={advance}>Run or resume simulation</button>)}
        <button className={button} onClick={download}>Export risk simulation JSON</button>
      </div>
      {state.result && <Results key={state.simulation_id} result={state.result} />}
    </div>}
  </section>;
}
