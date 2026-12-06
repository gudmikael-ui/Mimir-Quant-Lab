"use client";

import { useEffect, useRef, useState } from "react";
import { getOptimization, listOptimizations, optimizationAction, type OptimizationState } from "@/lib/api";

export const defaultOptimizationPlan = JSON.stringify({
  windows: { mode: "rolling", train_minutes: 180, validation_minutes: 90, test_minutes: 90,
    holdout_minutes: 90, warmup_minutes: 120, purge_minutes: 5, embargo_minutes: 5, folds: 2 },
  search: "grid",
  dimensions: [{ path: "risk.stop_distance", start: "1", stop: "3", step: "1" }],
  max_evaluations: 150,
  max_quote_visits: 500000,
}, null, 2);

const button = "min-h-10 rounded border border-[var(--border)] px-3 py-2 text-sm";
const table = "w-full border-collapse text-left text-xs [&_td]:border-b [&_td]:border-[var(--border)] [&_td]:p-2 [&_th]:p-2";
function number(value: string | null | undefined) {
  return value == null ? "Undefined" : Number(value).toLocaleString("en-US", { maximumFractionDigits: 4 });
}

function Sensitivity({ state }: { state: OptimizationState }) {
  const dimensions = state.manifest.spec.dimensions;
  const trials = state.manifest.candidates;
  const comparison = new Map(state.result?.selection.comparison.map((row) => [row.key, row]));
  const [slice, setSlice] = useState<Record<number, string>>({});
  const values = (index: number) => [...new Set(trials.map((trial) => trial.parameters[dimensions[index].path]))]
    .sort((a, b) => Number(a) - Number(b));
  const candidates = trials.filter((trial) => dimensions.slice(2).every((dim, index) =>
    trial.parameters[dim.path] === (slice[index + 2] ?? values(index + 2)[0])));
  const x = values(0);
  const y = dimensions.length > 1 ? values(1) : ["Score"];

  return (
    <section aria-label="Parameter sensitivity">
      <h3 className="font-semibold">Validation sensitivity</h3>
      <p className="text-xs">Mean multi-objective score. A dash marks an unsampled or invalid cell. Hover or focus a cell for its status.</p>
      <div className="flex flex-wrap gap-2">
        {dimensions.slice(2).map(({ path }, index) => (
          <label key={path} className="text-xs">{path} <select className="min-h-10 bg-[var(--surface)]"
            value={slice[index + 2] ?? values(index + 2)[0]}
            onChange={(event) => setSlice({ ...slice, [index + 2]: event.target.value })}>
            {values(index + 2).map((value) => <option key={value}>{value}</option>)}
          </select></label>
        ))}
      </div>
      <div className="overflow-x-auto">
        <table className={table}>
          <caption className="text-left text-xs">{dimensions[0].path}{dimensions[1] ? ` × ${dimensions[1].path}` : ""}</caption>
          <thead><tr><th scope="col">Value</th>{x.map((value) => <th key={value} scope="col">{value}</th>)}</tr></thead>
          <tbody>{y.map((vertical) => <tr key={vertical}><th scope="row">{vertical}</th>{x.map((horizontal) => {
            const trial = candidates.find((row) => row.parameters[dimensions[0].path] === horizontal &&
              (!dimensions[1] || row.parameters[dimensions[1].path] === vertical));
            const data = trial?.key && comparison.get(trial.key);
            return <td key={horizontal} tabIndex={trial ? 0 : undefined} title={data ? (data.eligible ? "Eligible" : "Rejected") : (trial?.rejected ?? "Unsampled")}
              style={data ? { background: `hsl(${Math.round(Number(data.score) * 150)} 38% 22%)`, color: "white" } : undefined}>
              {data ? number(data.score) : "—"}
            </td>;
          })}</tr>)}</tbody>
        </table>
      </div>
    </section>
  );
}

function Results({ state }: { state: OptimizationState }) {
  const result = state.result;
  if (!result) return null;
  return (
    <div className="space-y-4">
      <p>{result.attempted_configurations} attempted configurations · Fold-test pass fraction {number(result.out_of_sample.pass_fraction)}</p>
      <p>{result.selection.finalist ? `Development finalist ${result.selection.finalist.slice(0, 12)}` : "No development finalist"}
        {result.selection.isolated_optimum === true && " · Isolated validation optimum"}
        {result.out_of_sample.finalist_last_test_passed != null &&
          ` · Last chronological test ${result.out_of_sample.finalist_last_test_passed ? "passed" : "failed"}`}</p>
      {result.out_of_sample.rejections.length > 0 && <p className="break-words text-amber-400">{result.out_of_sample.rejections.join(" · ").replaceAll("_", " ")}</p>}
      <Sensitivity state={state} />
      <h3 className="font-semibold">In-sample and out-of-sample expectancy</h3>
      {result.out_of_sample.folds.length === 0 && <p className="text-sm">No candidate qualified for fold tests.</p>}
      {result.out_of_sample.folds.length > 0 && <div className="overflow-x-auto"><table className={table}>
        <thead><tr><th>Fold</th><th>Train</th><th>Validation</th><th>Test</th><th>Decision</th></tr></thead>
        <tbody>{result.out_of_sample.folds.map((row) => <tr key={row.fold}><th scope="row">{row.fold + 1}</th>
          <td>{number(row.train_expectancy)}</td><td>{number(row.validation_expectancy)}</td><td>{number(row.test_expectancy)}</td>
          <td>{row.rejections.length ? row.rejections.join(", ").replaceAll("_", " ") : "Pass"}</td></tr>)}</tbody>
      </table></div>}
      <details>
        <summary className="cursor-pointer font-semibold">Strategy configuration comparison</summary>
        <div className="overflow-x-auto"><table className={table}>
          <thead><tr><th>Parameters</th><th>Score</th><th>Stability</th><th>Eligible</th></tr></thead>
          <tbody>{result.selection.comparison.map((row) => <tr key={row.key}>
            <td>{Object.entries(row.parameters).map(([key, value]) => `${key} = ${value}`).join(", ")}</td>
            <td>{number(row.score)}</td><td>{number(row.stability)}</td><td>{row.eligible ? "Yes" : "No"}</td>
          </tr>)}</tbody>
        </table></div>
      </details>
      <details>
        <summary className="cursor-pointer font-semibold">Stress, sessions, regimes and balance checks</summary>
        <div className="overflow-x-auto"><table className={table}>
          <thead><tr><th>Fold</th><th>Scenario</th><th>Closed trades</th><th>Expectancy</th></tr></thead>
          <tbody>{result.history.filter((job) => job.task.phase.startsWith("test")).map((job, index) =>
            <tr key={index}><td>{job.task.fold + 1}</td><td className="break-words">{job.task.phase}</td>
              <td>{job.result.metrics?.closed_trades ?? "—"}</td>
              <td>{job.result.error ?? number(job.result.metrics?.expectancy)}
                {job.result.regimes && <ul>{Object.entries(job.result.regimes).map(([label, value]) =>
                  <li key={label}>{label} · {value.closed_trades} trades · Net {number(value.net_booked_pnl)}</li>)}</ul>}</td>
            </tr>)}</tbody>
        </table></div>
      </details>
      <p className="text-xs text-[var(--text-secondary)]">{result.selection_bias}</p>
      {state.holdout && <section aria-label="Final holdout" className="rounded border border-[var(--border)] p-3">
        <h3 className="font-semibold">Final holdout revealed</h3>
        <p>Expectancy {number(String(state.holdout.result.metrics?.expectancy ?? "") || null)} · {state.holdout.rejections.length
          ? state.holdout.rejections.join(" · ").replaceAll("_", " ") : "Passed configured holdout checks"}</p>
      </section>}
    </div>
  );
}

export function OptimizationPanel({ initial }: { initial?: OptimizationState }) {
  const [state, setState] = useState(initial);
  const [recent, setRecent] = useState<Awaited<ReturnType<typeof listOptimizations>>>([]);
  const [working, setWorking] = useState(false);
  const [compared, setCompared] = useState<OptimizationState>();
  const [error, setError] = useState("");
  const stopped = useRef(false);

  useEffect(() => {
    stopped.current = false;
    listOptimizations().then(setRecent).catch((failure: Error) => setError(failure.message));
    return () => { stopped.current = true; };
  }, []);

  async function run() {
    if (!state) return;
    stopped.current = false;
    setWorking(true);
    setError("");
    try {
      let current = state;
      try {
        while (!stopped.current && current.status !== "complete") {
          current = await optimizationAction("step", current.experiment_id);
          setState(current);
        }
      } finally {
        if (stopped.current && current.status !== "complete") {
          setState(await optimizationAction("pause", current.experiment_id));
        }
      }
    } catch (failure) {
      setError(failure instanceof Error ? failure.message : "Optimization failed.");
    } finally {
      setWorking(false);
    }
  }

  async function reveal() {
    if (!state || !window.confirm("Reveal the reserved final holdout for this finalist? This interval cannot be evaluated again by a different experiment in this archive.")) return;
    setWorking(true);
    setError("");
    try {
      setState(await optimizationAction("holdout", state.experiment_id));
    } catch (failure) {
      setError(failure instanceof Error ? failure.message : "Holdout reveal failed.");
    } finally {
      setWorking(false);
    }
  }

  function download() {
    if (!state) return;
    const url = URL.createObjectURL(new Blob([JSON.stringify(state, null, 2)], { type: "application/json" }));
    const link = document.createElement("a");
    link.href = url;
    link.download = `mimir-optimization-${state.experiment_id}.json`;
    document.body.appendChild(link);
    link.click();
    link.remove();
    window.setTimeout(() => URL.revokeObjectURL(url), 1000);
  }

  return (
    <section className="space-y-4" aria-label="Walk-forward experiments">
      <label className="block text-sm">Saved experiments
        <select className="block min-h-10 w-full bg-[var(--surface)]" value="" disabled={working}
          onChange={async (event) => {
            if (!event.target.value) return;
            setError("");
            try {
              setState(await getOptimization(event.target.value));
              setCompared(undefined);
            } catch (failure) {
              setError(failure instanceof Error ? failure.message : "Could not load experiment.");
            }
          }}>
          <option value="">Choose a previous experiment</option>
          {recent.map((item) => <option key={item.experiment_id} value={item.experiment_id}>
            {item.experiment_id.slice(0, 12)} · {item.status}
          </option>)}
        </select>
      </label>
      {error && <p role="alert" className="break-words text-sm text-red-400">{error}</p>}
      {state && <>
        <p className="rounded border border-amber-500/50 p-2 text-sm">
          {state.manifest.data.synthetic ? "Synthetic data · research diagnostics only" : "Operator-imported venue quote data"}
          {" · Fictional execution assumptions"}
        </p>
        <p className="break-all font-mono text-xs">{state.experiment_id}</p>
        <p role="status" className="text-sm">{state.completed_jobs} jobs checkpointed · {state.status}
          {state.status !== "complete" && ` · Up to ${state.manifest.budget.max_evaluations} jobs`}</p>
        {state.status !== "complete" && <progress className="w-full" aria-label="Optimization progress"
          max={state.manifest.budget.max_evaluations} value={state.completed_jobs} />}
        <div className="flex flex-wrap gap-2">
          {state.status !== "complete" && (working
            ? <button className={button} onClick={() => { stopped.current = true; }}>Cancel after current batch</button>
            : <button className={button} onClick={run}>Run or resume experiment</button>)}
          <button className={button} onClick={download}>Export experiment JSON</button>
          {state.result?.selection.finalist && !state.holdout && !state.result.out_of_sample.rejections.length &&
            <button className={button} disabled={working} onClick={reveal}>Reveal final holdout</button>}
        </div>
        <Results key={state.experiment_id} state={state} />
        {state.result && <section aria-label="Compare completed strategies" className="space-y-2">
          <label className="block text-sm">Compare with a completed experiment
            <select className="block min-h-10 w-full bg-[var(--surface)]" value={compared?.experiment_id ?? ""}
              onChange={async (event) => {
                if (!event.target.value) {
                  setCompared(undefined);
                  return;
                }
                try {
                  setCompared(await getOptimization(event.target.value));
                } catch (failure) {
                  setError(failure instanceof Error ? failure.message : "Could not compare experiments.");
                }
              }}>
              <option value="">Choose an experiment</option>
              {recent.filter((item) => item.status === "complete" && item.experiment_id !== state.experiment_id)
                .map((item) => <option key={item.experiment_id} value={item.experiment_id}>{item.experiment_id.slice(0, 12)}</option>)}
            </select>
          </label>
          {compared?.result && <>
            <p className="text-xs">Relative ranking scores use each experiment’s own candidate pool. Compare acceptance and test evidence alongside the exported data, windows and settings.</p>
            <div className="overflow-x-auto"><table className={table}>
              <thead><tr><th>Strategy</th><th>Dataset</th><th>Attempts</th><th>Test pass fraction</th><th>Development gate</th></tr></thead>
              <tbody>{[state, compared].map((item) => <tr key={item.experiment_id}>
                <td>{item.manifest.spec.research.strategy.name}</td>
                <td>{item.manifest.spec.research.snapshot_sha256.slice(0, 10)}</td>
                <td>{item.result?.attempted_configurations}</td>
                <td>{number(item.result?.out_of_sample.pass_fraction)}</td>
                <td>{item.result?.out_of_sample.rejections.length ? "Rejected" : "Pass"}</td>
              </tr>)}</tbody>
            </table></div>
          </>}
        </section>}
      </>}
    </section>
  );
}
