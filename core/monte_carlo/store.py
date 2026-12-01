"""Immutable manifests and bounded, resumable SQLite chunk processing."""

from collections import Counter
from contextlib import contextmanager
from decimal import Decimal
from hashlib import sha256
import sqlite3
import zlib

import numpy as np

from core.execution.engine import wire
from core.execution.models import PROFILES
from core.execution.tape import check_budget
from core.monte_carlo import engine, metrics, schema, source
from core.monte_carlo.engine import CHUNK, FIELDS, Observations, fan_steps, simulate, validate_sample
from core.monte_carlo.schema import Sample, Simulation
from core.monte_carlo.source import load_source
from core.optimization.store import BusyError, pack, verified
from core.research.runner import ENGINE_SHA256, RESEARCH_SHA256, digest, source_digest

STAMP = {"simulation": source_digest(__file__, engine.__file__, metrics.__file__, schema.__file__, source.__file__),
         "engine": ENGINE_SHA256, "research": RESEARCH_SHA256, "numpy": np.__version__,
         "rng": "PCG64/chunk-1000"}
MAX_RUNS = 40
MAX_ARCHIVE_RAW_BYTES = 192 * 1024 * 1024
BATCH = 5


class MonteCarlo:
    def __init__(self, quote_store):
        self.quote_store = quote_store
        self.path = quote_store.root / "monte-carlo.sqlite3"

    @contextmanager
    def connection(self, *, write=False):
        self.path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        db = sqlite3.connect(self.path, timeout=0.25)
        db.row_factory = sqlite3.Row
        try:
            db.execute("PRAGMA journal_mode = WAL")
            db.execute("PRAGMA max_page_count = 65536")
            self.setup(db)
            if write:
                db.execute("BEGIN IMMEDIATE")
            yield db
            if write:
                db.commit()
        except sqlite3.OperationalError as exc:
            if "locked" in str(exc):
                raise BusyError("Another Monte Carlo batch is running. Retry shortly.") from None
            if "full" in str(exc):
                raise ValueError("Monte Carlo archive reached its local storage budget.") from None
            raise
        finally:
            db.close()

    def setup(self, db):
        db.execute("""CREATE TABLE IF NOT EXISTS simulations (
            id TEXT PRIMARY KEY, manifest TEXT NOT NULL, samples TEXT NOT NULL,
            status TEXT NOT NULL DEFAULT 'running', completed INTEGER NOT NULL DEFAULT 0,
            result TEXT, result_hash TEXT, error TEXT, raw_bytes INTEGER NOT NULL
        )""")
        db.execute("""CREATE TABLE IF NOT EXISTS chunks (
            simulation TEXT NOT NULL, offset INTEGER NOT NULL, rows INTEGER NOT NULL,
            values_blob BLOB NOT NULL, sha256 TEXT NOT NULL, PRIMARY KEY(simulation, offset)
        )""")

    def lookup(self, db, key):
        row = db.execute("SELECT * FROM simulations WHERE id = ?", (key,)).fetchone()
        if row is None:
            raise ValueError("Unknown Monte Carlo simulation.")
        return row, verified(row["manifest"], key)

    def view_run(self, row, manifest):
        view = {"simulation_id": row["id"], "status": row["status"], "completed_paths": row["completed"],
                "manifest": manifest}
        if row["result"]:
            view.update(result=verified(row["result"], row["result_hash"]), result_sha256=row["result_hash"])
        if row["error"]:
            view["error"] = row["error"]
        return view

    def manifest(self, spec, observed, samples):
        payload = wire(spec.model_dump(exclude={"synthetic"}))
        if spec.synthetic is not None:
            payload["synthetic"] = {"label": "synthetic", "samples": samples}
        for scenario in payload["scenarios"]:
            if isinstance(scenario["profile"], str):
                scenario["profile"] = wire(PROFILES[scenario["profile"]].model_dump())
        payload["drawdowns"].sort(key=float)
        split = len(samples) // 2
        def mean(group):
            return wire(sum((Decimal(item["gross_usd"]) for item in group), Decimal(0)) / len(group)) if group else None

        diagnostics = {"regime_counts": dict(Counter(item["regime"] for item in samples)),
                       "first_half_mean_gross_usd": mean(samples[:split]),
                       "second_half_mean_gross_usd": mean(samples[split:])}
        return {"spec": payload, "source": observed, "sample_sha256": digest(samples), "sample_diagnostics": diagnostics,
                "interpretation": ("sequence_risk_fixed_sample" if spec.method == "permutation"
                                   else "empirical_distribution_and_sequence_uncertainty"),
                "sample_size": len(samples), "implementation": STAMP,
                "execution": "ledger_based_approximation"}

    def start(self, spec):
        observed, samples = load_source(self.quote_store, spec)
        frozen = wire([sample.model_dump() for sample in samples])
        manifest = self.manifest(spec, observed, frozen)
        key = digest(manifest)
        width = len(FIELDS) + len(fan_steps(spec.horizon))
        raw = spec.paths * len(spec.scenarios) * width * 8
        with self.connection(write=True) as db:
            if db.execute("SELECT 1 FROM simulations WHERE id = ?", (key,)).fetchone():
                return self.view_run(*self.lookup(db, key))
            runs, total = db.execute("SELECT COUNT(*), COALESCE(SUM(raw_bytes),0) FROM simulations").fetchone()
            if runs >= MAX_RUNS or total + raw > MAX_ARCHIVE_RAW_BYTES:
                raise ValueError("Local Monte Carlo archive reached its reservation budget.")
            db.execute("INSERT INTO simulations (id,manifest,samples,raw_bytes) VALUES (?,?,?,?)",
                       (key, pack(manifest), pack(frozen), raw))
            try:
                validate_sample(spec, Observations.from_samples(samples))
            except ValueError as exc:
                db.execute("UPDATE simulations SET status='failed', error=?, raw_bytes=0 WHERE id=?",
                           (str(exc), key))
            return self.view_run(*self.lookup(db, key))

    def list(self):
        with self.connection() as db:
            return [dict(row) for row in db.execute(
                "SELECT id AS simulation_id,status,completed AS completed_paths FROM simulations ORDER BY rowid DESC")]

    def get(self, key):
        with self.connection() as db:
            return self.view_run(*self.lookup(db, key))

    def pause(self, key):
        with self.connection(write=True) as db:
            self.lookup(db, key)
            db.execute("UPDATE simulations SET status='paused' WHERE id=? AND status='running'", (key,))
            return self.view_run(*self.lookup(db, key))

    def inputs(self, row, manifest):
        if manifest["implementation"] != STAMP:
            raise ValueError("Resume requires the pinned simulation implementation and NumPy version.")
        frozen = verified(row["samples"], manifest["sample_sha256"])
        payload = manifest["spec"].copy()
        if "synthetic" in payload:
            payload["synthetic"] = {"label": "synthetic", "samples": frozen}
        return Simulation.model_validate(payload), Observations.from_samples(
            [Sample.model_validate(sample) for sample in frozen])

    def finish(self, db, key, spec, width):
        summaries = []
        for index, scenario in enumerate(spec.scenarios):
            check_budget()
            paths = np.empty((spec.paths, width))
            progress = 0
            for offset, count, blob, checksum in db.execute(
                    "SELECT offset,rows,values_blob,sha256 FROM chunks WHERE simulation=? ORDER BY offset", (key,)):
                if sha256(blob).hexdigest() != checksum or offset != progress or count != min(CHUNK, spec.paths - offset):
                    raise ValueError("Monte Carlo chunk failed its integrity check.")
                expected = len(spec.scenarios) * count * width * 8
                decoder = zlib.decompressobj()
                raw = decoder.decompress(blob, expected + 1)
                if len(raw) != expected or not decoder.eof or decoder.unused_data:
                    raise ValueError("Monte Carlo chunk has an invalid shape.")
                paths[offset:offset + count] = np.frombuffer(raw, dtype="<f8").reshape(-1, count, width)[index]
                progress += count
            if progress != spec.paths:
                raise ValueError("Monte Carlo checkpoint is missing paths.")
            summaries.append(metrics.summarize(scenario, spec, paths))
        result = {"simulation_id": key, "paths_per_scenario": spec.paths, "confidence": spec.confidence,
                  "scenarios": summaries, "uncertainty": "Monte Carlo sampling uncertainty conditional on the observed sample.",
                  "limitations": [
                      "Resampling reuses the observed support and can miss unseen losses or regime shifts.",
                      "Segment boundaries, block length and regime templates alter the modeled dependence.",
                      "Trade-ledger margin and costs are approximations. Paths are not chronological quote replays.",
                  ]}
        db.execute("UPDATE simulations SET status='complete',result=?,result_hash=? WHERE id=?",
                   (pack(result), digest(result), key))

    def step(self, key):
        try:
            return self.advance(key)
        except (ArithmeticError, FloatingPointError, zlib.error) as exc:
            with self.connection(write=True) as db:
                db.execute("UPDATE simulations SET status='failed',error=? WHERE id=? AND status IN ('running','paused')",
                           (f"Numerical simulation failed: {type(exc).__name__}", key))
                return self.view_run(*self.lookup(db, key))

    def advance(self, key):
        with self.connection(write=True) as db:
            row, manifest = self.lookup(db, key)
            if row["status"] in ("complete", "failed"):
                return self.view_run(row, manifest)
            spec, data = self.inputs(row, manifest)
            progress = row["completed"]
            width = len(FIELDS) + len(fan_steps(spec.horizon))
            for _ in range(BATCH):
                if progress == spec.paths:
                    break
                check_budget()
                with np.errstate(divide="raise", invalid="raise", over="raise"):
                    values = simulate(spec, data, progress)
                blob = zlib.compress(values.astype("<f8", copy=False).tobytes(), level=3)
                count = values.shape[1]
                db.execute("INSERT INTO chunks VALUES (?,?,?,?,?)", (key, progress, count, blob, sha256(blob).hexdigest()))
                progress += count
            db.execute("UPDATE simulations SET status='running',completed=? WHERE id=?", (progress, key))
            if progress == spec.paths:
                self.finish(db, key, spec, width)
            return self.view_run(*self.lookup(db, key))
