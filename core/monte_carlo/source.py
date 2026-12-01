"""Read only sealed development fold-test ledgers, or explicit synthetic observations."""

from bisect import bisect_right
from collections import defaultdict
from decimal import Context, Decimal, ROUND_HALF_EVEN, localcontext

from core.execution.engine import wire
from core.monte_carlo.schema import Sample
from core.optimization.design import quote_slices
from core.optimization.evaluate import classify_regimes
from core.optimization.schema import Experiment
from core.optimization.store import Optimizer, verified
from core.research.analytics import position_results
from core.research.runner import digest, evaluate_tape
from core.research.schema import Strategy

MAX_TRADES = 2_000
PRECISION = Decimal("0.00000001")


def sample_text(value):
    return wire(value.quantize(PRECISION, rounding=ROUND_HALF_EVEN))


def extract(ledger, trades, marks, tape, regimes, profile, segment):
    index_by_key = {quote.key: index for index, quote in enumerate(tape)}
    events = defaultdict(list)
    for row in ledger.ledger:
        if row["kind"] in {"entry", "exit"}:
            events[row["position_id"]].append(row)
    regime_keys = [key for key, _ in regimes]
    samples = []
    contract_fx = profile.contract_size * profile.account_per_usd
    for trade in trades:
        if trade["status"] != "closed":
            continue
        fills = events[trade["position_id"]]
        entries = [item for item in fills if item["kind"] == "entry"]
        lots = trade["filled_lots"]
        vwap = sum(item["price_usd"] * item["lots"] for item in entries) / lots
        start = index_by_key[entries[0]["ts_us"], entries[0]["sequence"]]
        end = index_by_key[fills[-1]["ts_us"], fills[-1]["sequence"]]
        long = trade["side"] == "buy"
        adverse = max(Decimal(0), max(mark["balance"] - mark["equity"] for mark in marks[start:end + 1]))
        adverse /= lots * contract_fx
        costs = []
        for delay in range(1, 6):
            delta = Decimal(0)
            for item in fills:
                index = index_by_key[item["ts_us"], item["sequence"]]
                if index + delay >= len(tape):
                    delta = None
                    break
                buying = (item["kind"] == "entry") == long
                base, later = tape[index], tape[index + delay]
                change = later.ask - base.ask if buying else base.bid - later.bid
                delta -= change * item["lots"]
            costs.append(sample_text(delta / lots) if delta is not None else None)
        regime = bisect_right(regime_keys, tape[start].key) - 1
        spread = ((tape[start].ask - tape[start].bid) + (tape[end].ask - tape[end].bid)) / 2
        samples.append(Sample.model_validate({
            "segment": segment, "regime": regimes[regime][1].replace("/", "-") if regime >= 0 else "warmup",
            "entry_usd": sample_text(vwap), "gross_usd": sample_text(trade["gross_pnl"] / (lots * contract_fx)),
            "risk_usd": sample_text(trade["planned_risk"] / (ledger.orders[trade["position_id"]].request.lots * contract_fx)),
            "adverse_usd": sample_text(adverse), "spread_usd": sample_text(spread),
            "financing_usd": sample_text(trade["financing"] / (lots * contract_fx)),
            "delay_delta_usd": costs,
        }))
    return samples


def load_source(quote_store, spec):
    if spec.synthetic is not None:
        return {"kind": "explicit_synthetic", "synthetic": True}, spec.synthetic.samples
    optimizer = Optimizer(quote_store)
    # Read only the development columns. The reveal document is outside this query.
    with optimizer.connection() as db:
        row = db.execute("SELECT manifest, final, final_hash FROM experiments WHERE id = ? AND status = 'complete'",
                         (spec.experiment_id,)).fetchone()
        if row is None:
            raise ValueError("Choose a completed walk-forward experiment with out-of-sample fold tests.")
        manifest = verified(row["manifest"], spec.experiment_id)
        development = verified(row["final"], row["final_hash"])
        development_hash = row["final_hash"]
    plan = Experiment.model_validate(manifest["spec"])
    chosen = [item for item in development["history"] if item["task"]["phase"] == "test" and
              "error" not in item["result"]]
    details = {"kind": "walk_forward_fold_tests", "experiment_id": spec.experiment_id,
               "synthetic": manifest["data"]["synthetic"], "development_sha256": development_hash,
               "development_rejections": development["out_of_sample"]["rejections"],
               "dataset_sha256": plan.research.snapshot_sha256,
               "excluded_failed_folds": sum(item["task"]["phase"] == "test" and "error" in item["result"]
                                            for item in development["history"])}
    if not chosen:
        return {**details, "folds": []}, []
    by_key = {item["key"]: item["strategy"] for item in manifest["candidates"] if "key" in item}
    _, quotes = optimizer.load_quotes(plan)
    times = [quote.ts for quote in quotes]
    samples = []
    fold_pins = []
    excluded_open = 0
    with localcontext(Context(prec=80)):
        for item in chosen:
            task = item["task"]
            warm, left, right = quote_slices(times, task["bounds"], plan.windows.warmup_minutes)
            profile = plan.research.profile
            strategy = Strategy.model_validate(by_key[task["candidate"]])
            request = plan.research.model_copy(update={"strategy": strategy})
            observed = quotes[left:right]
            ledger, research, marks = evaluate_tape(request, profile, observed, warmup=quotes[warm:left])
            ledger_hash = digest(ledger.ledger)
            if ledger_hash != item["result"]["ledger_sha256"]:
                raise ValueError("Fold-test ledger replay no longer matches the pinned result.")
            trades = position_results(ledger, research.risk_by_position)
            regimes = classify_regimes(quotes[warm:right])
            segment = f"fold-{task['fold'] + 1}"
            samples.extend(extract(ledger, trades, marks, observed, regimes, profile, segment))
            excluded_open += len(ledger.positions)
            fold_pins.append({"segment": segment, "ledger_sha256": ledger_hash, "bounds": task["bounds"]})
            if len(samples) > MAX_TRADES:
                raise ValueError("Source exceeds the 2,000 closed-trade bound.")
    return {**details, "folds": fold_pins, "excluded_open_positions": excluded_open}, samples
