"""Local, single-owner checkpoints, content cache and holdout reveal journal."""

from contextlib import contextmanager
from decimal import Context, localcontext
import json
from pathlib import Path
import sqlite3

import tzdata

from core.execution.engine import wire
from core.execution.tape import check_budget, load_tape
from core.optimization import design, evaluate, ranking, schema
from core.optimization.schema import Experiment
from core.research.runner import ENGINE_SHA256, RESEARCH_SHA256, digest, source_digest

OPTIMIZER_SHA256 = source_digest(__file__, design.__file__, evaluate.__file__, ranking.__file__, schema.__file__)
IMPLEMENTATION = {"engine": ENGINE_SHA256, "research": RESEARCH_SHA256, "optimizer": OPTIMIZER_SHA256,
                  "tzdata": tzdata.__version__}
BATCH = 8
MAX_EXPERIMENTS = 64
MAX_SNAPSHOT_ROWS = 150_000


class BusyError(ValueError):
    pass


def pack(value):
    return json.dumps(wire(value), sort_keys=True, separators=(",", ":"), ensure_ascii=False)


def verified(payload, expected):
    value = json.loads(payload)
    if digest(value) != expected:
        raise ValueError("Local optimization artifact failed its content hash check.")
    return value


class Optimizer:
    def __init__(self, quote_store):
        self.quote_store = quote_store
        self.path = quote_store.root / "optimization.sqlite3"

    @contextmanager
    def connection(self, *, write=False):
        self.path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        db = sqlite3.connect(self.path, timeout=0.25)
        db.row_factory = sqlite3.Row
        try:
            db.execute("PRAGMA journal_mode = WAL")
            db.execute("PRAGMA max_page_count = 16384")
            db.executescript("""
                CREATE TABLE IF NOT EXISTS experiments (
                    id TEXT PRIMARY KEY, manifest TEXT NOT NULL,
                    status TEXT NOT NULL DEFAULT 'running', cursor INTEGER NOT NULL DEFAULT 0,
                    final TEXT, final_hash TEXT,
                    holdout TEXT, holdout_hash TEXT
                );
                CREATE TABLE IF NOT EXISTS cache (
                    key TEXT PRIMARY KEY, result TEXT NOT NULL, hash TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS history (
                    experiment TEXT NOT NULL, ordinal INTEGER NOT NULL, task TEXT NOT NULL,
                    cache_key TEXT NOT NULL, cache_hit INTEGER NOT NULL,
                    PRIMARY KEY (experiment, ordinal)
                );
                CREATE TABLE IF NOT EXISTS spans (
                    dataset TEXT NOT NULL, development_start INTEGER NOT NULL, development_end INTEGER NOT NULL,
                    holdout_start INTEGER NOT NULL, holdout_end INTEGER NOT NULL, experiment TEXT PRIMARY KEY
                );
                CREATE TABLE IF NOT EXISTS reveals (
                    dataset TEXT NOT NULL, start INTEGER NOT NULL, end INTEGER NOT NULL,
                    experiment TEXT PRIMARY KEY
                );
            """)
            if write:
                db.execute("BEGIN IMMEDIATE")
            yield db
            if write:
                db.commit()
        except sqlite3.OperationalError as exc:
            if "locked" in str(exc):
                raise BusyError("Another optimization step is running. Retry shortly.") from None
            if "full" in str(exc):
                raise ValueError("Optimization archive reached its local storage budget.") from None
            raise
        finally:
            db.close()

    def read(self, db, key):
        row = db.execute("SELECT * FROM experiments WHERE id = ?", (key,)).fetchone()
        if row is None:
            raise ValueError("Unknown optimization experiment.")
        return row, verified(row["manifest"], key)

    def list(self):
        with self.connection() as db:
            return [dict(row) for row in db.execute("SELECT id AS experiment_id, status, cursor AS completed_jobs FROM experiments ORDER BY rowid DESC")]

    def view(self, row, manifest):
        result = {"experiment_id": row["id"], "manifest": manifest, "status": row["status"],
                  "completed_jobs": row["cursor"],
                  "selection_jobs": len(manifest["folds"]) * 3 *
                  sum("key" in trial for trial in manifest["candidates"])}
        if row["final"]:
            result["result"] = verified(row["final"], row["final_hash"])
            result["result_sha256"] = row["final_hash"]
        if row["holdout"]:
            result["holdout"] = verified(row["holdout"], row["holdout_hash"])
            result["holdout_sha256"] = row["holdout_hash"]
        return result

    def get(self, key):
        with self.connection() as db:
            return self.view(*self.read(db, key))

    def require_untouched_development(self, db, manifest, key):
        spec = manifest["spec"]
        dataset = spec["research"]["dataset_id"]
        left = manifest["folds"][0]["train"][0]
        right = manifest["folds"][-1]["test"][1]
        if db.execute('''SELECT 1 FROM reveals WHERE dataset = ? AND start < ? AND end > ?
                         AND experiment <> ?''', (dataset, right, left, key)).fetchone():
            raise ValueError("Development overlaps an already revealed holdout for this dataset.")

    def load_quotes(self, spec):
        identity = spec.research
        data = self.quote_store.get_dataset(identity.dataset_id, identity.snapshot_sha256)
        if data["quote_count"] > MAX_SNAPSHOT_ROWS:
            raise ValueError("Optimization requires a snapshot with at most 150,000 quotes.")
        return load_tape(self.quote_store, identity, identity.profile, check_gaps=False)

    def reserve(self, db, manifest, key):
        dataset = manifest["spec"]["research"]["dataset_id"]
        left = manifest["folds"][0]["train"][0]
        right = manifest["folds"][-1]["test"][1]
        start, end = manifest["holdout"]
        if db.execute("""SELECT 1 FROM spans WHERE dataset = ? AND (
                (holdout_start < ? AND holdout_end > ?) OR (development_start < ? AND development_end > ?))""",
                      (dataset, right, left, end, start)).fetchone():
            raise ValueError("This plan crosses a development/holdout boundary already reserved in this archive.")
        db.execute("INSERT INTO spans VALUES (?, ?, ?, ?, ?, ?)", (dataset, left, right, start, end, key))

    def start(self, supplied):
        with localcontext(Context(prec=80)), self.connection(write=True) as db:
            spec = Experiment.model_validate(design.normalized(supplied))
            folds, holdout = design.chronological_windows(spec)
            trials, cardinality = design.candidates(spec)
            data, quotes = self.load_quotes(spec)
            budget = design.budget_experiment(spec, trials, folds, holdout, [quote.ts for quote in quotes])
            manifest = {"spec": design.normalized(spec), "folds": folds, "holdout": holdout,
                        "candidates": trials, "search_space": cardinality, "implementation": IMPLEMENTATION,
                        "budget": budget, "data": {key: data[key] for key in ("source", "venue", "synthetic", "instrument")}}
            key = digest(manifest)
            existing = db.execute("SELECT * FROM experiments WHERE id = ?", (key,)).fetchone()
            if existing:
                return self.view(existing, manifest)
            self.require_untouched_development(db, manifest, key)
            if db.execute("SELECT COUNT(*) FROM experiments").fetchone()[0] >= MAX_EXPERIMENTS:
                raise ValueError("Local optimization archive reached 64 experiments.")
            self.reserve(db, manifest, key)
            db.execute("INSERT INTO experiments (id, manifest) VALUES (?, ?)", (key, pack(manifest)))
            return self.view(*self.read(db, key))

    def load_history(self, db, key):
        results = []
        for row in db.execute('''SELECT history.task, history.cache_hit, cache.result, cache.hash
                                 FROM history JOIN cache ON history.cache_key = cache.key
                                 WHERE experiment = ? ORDER BY ordinal''', (key,)):
            results.append((json.loads(row["task"]), verified(row["result"], row["hash"]), bool(row["cache_hit"])))
        return results

    def task_result(self, db, spec, quotes, times, task):
        research = design.normalized(spec)["research"]
        execution = {key: value for key, value in task.items() if key not in ("fold", "phase", "candidate")}
        cache_key = digest({"implementation": IMPLEMENTATION, "execution": execution,
                            "dataset_sha256": research["snapshot_sha256"],
                            "profile": research["profile"], "initial_balance": research["initial_balance"],
                            "warmup_minutes": spec.windows.warmup_minutes, "input_start": research["start"]})
        row = db.execute("SELECT result, hash FROM cache WHERE key = ?", (cache_key,)).fetchone()
        if row:
            return cache_key, verified(row["result"], row["hash"]), True
        result = evaluate.evaluate(spec, quotes, times, task)
        db.execute("INSERT INTO cache VALUES (?, ?, ?)", (cache_key, pack(result), digest(result)))
        return cache_key, result, False

    def step(self, key):
        with localcontext(Context(prec=80)), self.connection(write=True) as db:
            row, manifest = self.read(db, key)
            if row["status"] == "complete":
                return self.view(row, manifest)
            if manifest["implementation"] != IMPLEMENTATION:
                raise ValueError("Checkpoint uses a different implementation. Start a new experiment.")
            self.require_untouched_development(db, manifest, key)
            spec = Experiment.model_validate(manifest["spec"])
            folds, trials = manifest["folds"], manifest["candidates"]
            jobs = ranking.selection_jobs(spec, trials, folds)
            selection_boundary = len(jobs)
            history = self.load_history(db, key)
            position = row["cursor"]
            if len(history) != position:
                raise ValueError("Checkpoint history is incomplete.")
            selection = None
            if position >= selection_boundary:
                selection = ranking.build_selection(spec, trials, folds,
                                                    [(task, result) for task, result, _ in history[:selection_boundary]])
                jobs.extend(ranking.diagnostics_jobs(spec, trials, folds, selection))
            if any(task != jobs[index] for index, (task, _, _) in enumerate(history)):
                raise ValueError("Optimization checkpoint tasks do not match the pinned plan.")
            if row["status"] == "paused":
                db.execute("UPDATE experiments SET status = 'running' WHERE id = ?", (key,))
            # A selection checkpoint is committed before any out-of-sample test is run.
            stop = min(len(jobs), position + BATCH)
            if position < stop:
                _, quotes = self.load_quotes(spec)
                times = [quote.ts for quote in quotes]
                for ordinal in range(position, stop):
                    check_budget()
                    task = jobs[ordinal]
                    cache_key, result, hit = self.task_result(db, spec, quotes, times, task)
                    db.execute("INSERT INTO history VALUES (?, ?, ?, ?, ?)",
                               (key, ordinal, pack(task), cache_key, int(hit)))
                    history.append((task, result, hit))
                db.execute("UPDATE experiments SET cursor = ? WHERE id = ?", (stop, key))
            if selection is not None and stop == len(jobs):
                output = {
                    "experiment_id": key, "selection": selection,
                    "out_of_sample": ranking.out_of_sample(spec, selection, [(task, result) for task, result, _ in history]),
                    "history": [{"task": {k: v for k, v in task.items() if k != "strategy"}, "result": result}
                                for task, result, _ in history],
                    "attempted_configurations": len(trials),
                    "evaluated_configurations": sum("key" in trial for trial in trials),
                    "terminal_jobs": len(history),
                    "selection_bias": "Repeated configurations on correlated folds inflate apparent performance. No multiple-testing adjustment or statistical significance is claimed.",
                }
                db.execute("UPDATE experiments SET status = 'complete', final = ?, final_hash = ? WHERE id = ?",
                           (pack(output), digest(output), key))
            response = self.view(*self.read(db, key))
            response["cache_hits"] = sum(hit for _, _, hit in history)
            return response

    def pause(self, key):
        with self.connection(write=True) as db:
            row, _ = self.read(db, key)
            if row["status"] != "complete":
                db.execute("UPDATE experiments SET status = 'paused' WHERE id = ?", (key,))
            return self.view(*self.read(db, key))

    def reveal(self, key):
        with localcontext(Context(prec=80)), self.connection(write=True) as db:
            row, manifest = self.read(db, key)
            if row["holdout"]:
                return self.view(row, manifest)
            if row["status"] != "complete":
                raise ValueError("Complete the development experiment before revealing the holdout.")
            self.require_untouched_development(db, manifest, key)
            if manifest["implementation"] != IMPLEMENTATION:
                raise ValueError("Holdout requires the pinned implementation.")
            final = verified(row["final"], row["final_hash"])
            finalist = final["selection"]["finalist"]
            if not finalist:
                raise ValueError("No eligible finalist. The reserved holdout remains sealed.")
            if final["out_of_sample"]["rejections"]:
                raise ValueError("The finalist failed development robustness gates. The holdout remains sealed.")
            spec = Experiment.model_validate(manifest["spec"])
            start, end = manifest["holdout"]
            dataset = spec.research.dataset_id
            if db.execute("SELECT 1 FROM reveals WHERE dataset = ? AND start < ? AND end > ?",
                          (dataset, end, start)).fetchone():
                raise ValueError("This holdout overlaps a previously revealed interval for this dataset.")
            db.execute("INSERT INTO reveals VALUES (?, ?, ?, ?)", (dataset, start, end, key))
            _, quotes = self.load_quotes(spec)
            candidate = next(trial for trial in manifest["candidates"] if trial.get("key") == finalist)
            task = ranking.candidate_task(-1, "holdout", candidate, [start, end], regimes=True)
            result = evaluate.evaluate(spec, quotes, [quote.ts for quote in quotes], task)
            holdout = {"experiment_id": key, "development_sha256": row["final_hash"], "candidate": finalist,
                       "bounds": [start, end], "result": result, "rejections": ranking.rejects(result, spec.score)}
            db.execute("UPDATE experiments SET holdout = ?, holdout_hash = ? WHERE id = ?",
                       (pack(holdout), digest(holdout), key))
            return self.view(*self.read(db, key))
