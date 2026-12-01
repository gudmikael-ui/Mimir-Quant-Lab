"""Single-owner, append-only strategy lifecycles and content-addressed evidence."""

from contextlib import contextmanager
from decimal import Context, localcontext
import sqlite3

from core.execution.engine import wire
from core.execution.models import PROFILES
from core.governance import analytics, evidence, portfolio, schema
from core.governance.analytics import order_rows
from core.governance.evidence import collect
from core.governance.portfolio import analyze_portfolio
from core.optimization.store import BusyError, pack, verified
from core.research.runner import ENGINE_SHA256, RESEARCH_SHA256, digest, source_digest

IMPLEMENTATION = {
    "engine": ENGINE_SHA256, "research": RESEARCH_SHA256,
    "governance": source_digest(__file__, analytics.__file__, evidence.__file__, portfolio.__file__, schema.__file__),
}
TRANSITIONS = {
    "discovered": {"candidate", "archived"},
    "candidate": {"under_research", "rejected", "archived"},
    "under_research": {"rejected", "validated_for_paper_testing", "suspended", "archived"},
    "rejected": {"under_research", "archived"},
    "validated_for_paper_testing": {"paper_testing", "suspended", "archived"},
    "paper_testing": {"suspended", "archived"},
    "suspended": {"under_research", "archived"},
    "archived": set(),
}
MAX_RECORDS = 128


class Registry:
    def __init__(self, store):
        self.store = store
        self.path = store.root / "governance.sqlite3"

    @contextmanager
    def connection(self, write=False):
        self.path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        db = sqlite3.connect(self.path, timeout=0.25)
        db.row_factory = sqlite3.Row
        try:
            db.execute("PRAGMA journal_mode=WAL")
            db.execute("PRAGMA max_page_count=16384")
            db.executescript("""
                CREATE TABLE IF NOT EXISTS assets (id TEXT PRIMARY KEY, body TEXT NOT NULL);
                CREATE TABLE IF NOT EXISTS lifecycle (
                    id TEXT PRIMARY KEY, strategy TEXT NOT NULL, body TEXT NOT NULL,
                    UNIQUE(strategy, id)
                );
                CREATE TABLE IF NOT EXISTS qualifications (
                    dataset TEXT NOT NULL, snapshot TEXT NOT NULL, id TEXT NOT NULL, body TEXT NOT NULL,
                    PRIMARY KEY(dataset, snapshot)
                );
                CREATE TABLE IF NOT EXISTS evaluations (id TEXT PRIMARY KEY, body TEXT NOT NULL);
            """)
            if write:
                db.execute("BEGIN IMMEDIATE")
            yield db
            if write:
                db.commit()
        except sqlite3.OperationalError as exc:
            if "locked" in str(exc):
                raise BusyError("Governance archive is busy. Retry shortly.") from None
            if "full" in str(exc):
                raise ValueError("Governance archive reached its disk allocation.") from None
            raise
        finally:
            db.close()

    def item(self, db, key):
        row = db.execute("SELECT body FROM assets WHERE id=?", (key,)).fetchone()
        if row is None:
            raise ValueError("Unknown registered strategy.")
        return verified(row["body"], key)

    def events(self, db, key):
        rows = [{"event_id": row["id"], **verified(row["body"], row["id"])}
                for row in db.execute("SELECT id,body FROM lifecycle WHERE strategy=? ORDER BY rowid", (key,))]
        previous = None
        for row in rows:
            if row["previous"] != previous or row["strategy_id"] != key:
                raise ValueError("Lifecycle event chain is invalid.")
            previous = row["event_id"]
        return rows

    def append(self, db, key, state, previous, reason, evidence_id=None):
        if len(self.events(db, key)) >= MAX_RECORDS:
            raise ValueError("Lifecycle event limit reached.")
        event = {"version": "mimir-lifecycle/1", "strategy_id": key, "state": state, "previous": previous,
                 "reason": reason, "evidence": evidence_id}
        event_id = digest(event)
        db.execute("INSERT INTO lifecycle VALUES (?,?,?)", (event_id, key, pack(event)))

    def register(self, submission):
        body = wire({"version": "mimir-strategy-registry/1", **submission.model_dump()})
        body["parents"] = sorted(set(body["parents"]))
        key = digest(body)
        with self.connection(True) as db:
            if not db.execute("SELECT 1 FROM assets WHERE id=?", (key,)).fetchone():
                if db.execute("SELECT COUNT(*) FROM assets").fetchone()[0] >= MAX_RECORDS:
                    raise ValueError("Strategy registry limit reached.")
                for parent in body["parents"]:
                    self.item(db, parent)
                db.execute("INSERT INTO assets VALUES (?,?)", (key, pack(body)))
                self.append(db, key, "discovered", None, submission.note)
            return {"strategy_id": key, **body, "history": self.events(db, key)}

    def strategies(self):
        with self.connection() as db:
            return [{"strategy_id": row["id"], **verified(row["body"], row["id"]),
                     "history": self.events(db, row["id"])}
                    for row in db.execute("SELECT id,body FROM assets ORDER BY id")]

    def get_evaluation(self, key, db=None):
        if db is None:
            with self.connection() as reader:
                return self.get_evaluation(key, reader)
        row = db.execute("SELECT body FROM evaluations WHERE id=?", (key,)).fetchone()
        if row is None:
            raise ValueError("Unknown governance evaluation.")
        return {"evaluation_id": key, **verified(row["body"], key)}

    def evaluations(self):
        with self.connection() as db:
            return [row["id"] for row in db.execute("SELECT id FROM evaluations ORDER BY rowid DESC")]

    def transition(self, request):
        key = request.strategy_id
        with self.connection(True) as db:
            data = self.item(db, key)
            history = self.events(db, key)
            previous = history[-1]
            if previous["event_id"] != request.expected_event or request.state not in TRANSITIONS[previous["state"]]:
                raise ValueError("Lifecycle transition is invalid or the expected event is stale.")
            row = None
            if request.evidence:
                result = self.get_evaluation(request.evidence, db)
                row = next((item for item in result["ranking"] if item["strategy_id"] == key), None)
                if row is None:
                    raise ValueError("Evaluation has no evidence for this registered strategy.")
            if request.state in {"validated_for_paper_testing", "paper_testing"} and (
                    row is None or row["synthetic"] or not row["eligible"] or not row["paper_gate_passed"]):
                raise ValueError("Paper validation requires matching, qualified, non-synthetic evidence passing every default gate.")
            self.append(db, key, request.state, previous["event_id"], request.reason, request.evidence)
            return {"strategy_id": key, **data, "history": self.events(db, key)}

    def qualify(self, decision):
        data = self.store.get_dataset(decision.dataset_id, decision.snapshot_sha256)
        if data["synthetic"]:
            raise ValueError("Synthetic snapshots cannot be qualified for paper validation.")
        references = [row for row in self.store.history(decision.dataset_id)
                      if row["dataset_sha256"] == decision.snapshot_sha256]
        if not references:
            raise ValueError("The snapshot has no pinned import provenance.")
        body = {**decision.model_dump(), "version": "mimir-operator-qualification/1",
                "import_hashes": sorted({row["input_sha256"] for row in references})}
        key = digest(body)
        with self.connection(True) as db:
            previous = db.execute("SELECT id FROM qualifications WHERE dataset=? AND snapshot=?",
                                  (decision.dataset_id, decision.snapshot_sha256)).fetchone()
            if previous and previous["id"] != key:
                raise ValueError("This snapshot already has a qualification record.")
            if not previous:
                if db.execute("SELECT COUNT(*) FROM qualifications").fetchone()[0] >= MAX_RECORDS:
                    raise ValueError("Qualification registry limit reached.")
                db.execute("INSERT INTO qualifications VALUES (?,?,?,?)",
                           (decision.dataset_id, decision.snapshot_sha256, key, pack(body)))
        return {"qualification_id": key, **body}

    def qualification(self, dataset, snapshot):
        with self.connection() as db:
            row = db.execute("SELECT id,body FROM qualifications WHERE dataset=? AND snapshot=?", (dataset, snapshot)).fetchone()
            return {"qualification_id": row["id"], **verified(row["body"], row["id"])} if row else None

    def evaluate(self, spec):
        profile = PROFILES[spec.profile] if isinstance(spec.profile, str) else spec.profile
        spec = spec.model_copy(update={"profile": profile, "candidates": sorted(spec.candidates, key=lambda item: item.strategy_id),
                                      "allocations": sorted(spec.allocations, key=lambda item: item.strategy_id)})
        with self.connection() as db:
            registrations = {item.strategy_id: self.item(db, item.strategy_id) for item in spec.candidates}
        with localcontext(Context(prec=80)):
            work = [0]
            rows = {item.strategy_id: collect(self.store, self, registrations[item.strategy_id], item, spec, profile, work)
                    for item in spec.candidates}
            for item in rows.values():
                item.row["paper_gate_passed"] = all(row["passed"] for row in analytics.gate_results(
                    item.row["metrics"], schema.Gates()))
            ranked, front = order_rows([item.row for item in rows.values()])
            body = wire({"manifest": spec.model_dump(), "implementation": IMPLEMENTATION, "ranking": ranked,
                         "eligible_pareto_front": front, "portfolio": analyze_portfolio(rows, spec, profile),
                         "holdout": "excluded", "primary_return": "geometric_daily_observed_oos"})
        key = digest(body)
        with self.connection(True) as db:
            if not db.execute("SELECT 1 FROM evaluations WHERE id=?", (key,)).fetchone():
                if db.execute("SELECT count(*) FROM evaluations").fetchone()[0] >= MAX_RECORDS:
                    raise ValueError("Evaluation registry limit reached.")
                db.execute("INSERT INTO evaluations VALUES (?,?)", (key, pack(body)))
        return {"evaluation_id": key, **body}
