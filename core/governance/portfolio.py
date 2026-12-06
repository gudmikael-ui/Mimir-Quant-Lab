"""Canonical shared-account fills of independently planned sleeve instructions."""

from bisect import bisect_right
from collections import Counter, defaultdict
from decimal import Decimal, ROUND_DOWN

from core.data.quote_import import parse_timestamp
from core.execution.engine import ZERO, ExecutionLedger, wire
from core.execution.models import Cancellation, Submission
from core.execution.tape import check_budget
from core.governance.analytics import correlation, net_returns
from core.research.runner import digest, evaluate_tape

MAX_VISITS = 500_000


def joint_fold(sleeves, profile, balance, *, policy=None):
    template = sleeves[0][1]
    plans = defaultdict(list)
    isolated_skips = 0
    regime_keys = [key for key, _ in template.regimes]
    for member, fold, request, allocation in sleeves:
        if not allocation.capital_weight or not allocation.risk_multiplier:
            continue
        minor = Decimal(1).scaleb(-profile.currency_decimals)
        cash = (balance * allocation.capital_weight).quantize(minor, rounding=ROUND_DOWN)
        if not cash:
            raise ValueError("A funded sleeve rounds to zero in the account currency.")
        risk = request.strategy.risk
        amount = risk.amount * allocation.risk_multiplier
        if risk.sizing == "fixed":
            amount *= allocation.capital_weight
        planned = request.model_copy(update={"initial_balance": cash, "strategy": request.strategy.model_copy(
            update={"risk": risk.model_copy(update={"amount": amount})})})
        _, research, _ = evaluate_tape(planned, profile, fold.tape, warmup=fold.warmup)
        isolated_skips += sum(item["reason"] != "stop_warmup" for item in research.skips)
        for data in research.actions:
            item = wire({key: value for key, value in data.items() if key != "completed_candle_end_us"})
            key = parse_timestamp(item["at"]), item["sequence"]
            plans[key].append((member, item))
    ledger = ExecutionLedger(profile, balance, exposure_limit=min(
        request.strategy.risk.max_exposure_fraction for _, _, request, _ in sleeves))
    marks = []
    prior = None
    overlap = peak_active = routed_skips = open_requests = 0
    long_short_overlap = 0
    peak_gross = peak_net = ZERO
    for index, quote in enumerate(template.tape):
        if index % 128 == 0:
            check_budget()
        ledger.process(quote, prior)
        account = ledger.account(quote)
        long, short = ZERO, ZERO
        active = set()
        for position_id, position in ledger.positions.items():
            active.add(position_id.split("-", 1)[0])
            if position.entry.side == "buy":
                long += position.lots
            else:
                short += position.lots
        overlap += len(active) > 1
        long_short_overlap += bool(long and short)
        peak_active = max(peak_active, len(active))
        gross = ledger.value(long + short, quote.ask)
        net = ledger.value(abs(long - short), quote.ask)
        peak_gross, peak_net = max(peak_gross, gross), max(peak_net, net)
        marks.append({"ts_us": quote.ts, "equity": account["equity"], "gross_exposure": gross})
        for member, instruction in sorted(plans.get(quote.key, []), key=lambda pair: (
                pair[1]["action"] != "cancel", not pair[1].get("reduce_position"), pair[0])):
            action = dict(instruction)
            action["order_id"] = f"{member[:20]}-{action['order_id']}"
            if action.get("reduce_position"):
                action["reduce_position"] = f"{member[:20]}-{action['reduce_position']}"
            if action["action"] == "submit" and not action.get("reduce_position"):
                if policy:
                    point = bisect_right(regime_keys, quote.key) - 1
                    label = template.regimes[point][1] if point >= 0 else "warmup"
                    if policy.routes.get(label, "no-trade") != member:
                        routed_skips += 1
                        continue
                open_requests += 1
            ledger.observe((Cancellation if action["action"] == "cancel" else Submission).model_validate(action), quote)
        prior = quote
    fills = len({row["order_id"] for row in ledger.ledger if row["kind"] == "entry"})
    peak = balance
    drawdown = ZERO
    for mark in marks:
        peak = max(peak, mark["equity"])
        drawdown = max(drawdown, (peak - mark["equity"]) / peak)
    return marks, {
        "balance": ledger.cash, "net_pnl": marks[-1]["equity"] - balance,
        "drawdown": drawdown, "commission": ledger.commissions, "financing": ledger.financing,
        "shared_margin_rejections": sum(row.get("reason") in ("insufficient_initial_margin", "insufficient_fill_margin",
                                                               "exposure_limit") for row in ledger.ledger),
        "entry_requests": open_requests, "entry_fills": fills, "isolated_size_rejections": isolated_skips,
        "no_trade_routed": routed_skips, "liquidated": ledger.liquidated,
        "depleted": any(mark["equity"] <= 0 for mark in marks),
        "peak_gross": peak_gross, "peak_absolute_net": peak_net, "peak_active_sleeves": peak_active,
        "overlap_quotes": overlap, "long_short_overlap_quotes": long_short_overlap,
        "quote_events": len(marks), "ledger_sha256": digest(ledger.ledger),
    }


def analyze_portfolio(evidence, spec, profile):
    members = [(allocation, evidence[allocation.strategy_id]) for allocation in spec.allocations]
    values = list(evidence.values())
    pairs = []
    for i, left in enumerate(values):
        for right in values[i + 1:]:
            aligned = left.request.dataset_id == right.request.dataset_id and (
                left.request.snapshot_sha256 == right.request.snapshot_sha256)
            pairs.append({"left": left.row["strategy_id"], "right": right.row["strategy_id"],
                          "same_snapshot": aligned, **correlation(left.row["returns"]["daily"], right.row["returns"]["daily"])})
    result = {"correlations": pairs, "instrument": "XAUUSD", "independent_asset_count": 1,
              "execution": "canonical_shared_account_with_isolated_sleeve_instructions",
              "cash_benchmark": {"net_return": 0, "drawdown": 0},
              "single_strategy": [{"strategy_id": item.row["strategy_id"], "net_pnl": item.row["oos_net_pnl"],
                                   "daily_return": item.row["returns"]["geometric_daily"],
                                   "eligible": item.row["eligible"]} for item in values]}
    if not members:
        return result
    reference = members[0][1]
    signature = [fold.bounds for fold in reference.folds]
    if not signature or any(item.request.dataset_id != reference.request.dataset_id
                            or item.request.snapshot_sha256 != reference.request.snapshot_sha256
                            or [fold.bounds for fold in item.folds] != signature
                            for _, item in members):
        return {**result, "rejection": "joint_validation_requires_same_snapshot_and_test_windows"}
    if sum(len(fold.tape) + len(fold.warmup) for fold in reference.folds) * (len(members) + 1) * (
            2 if spec.policy else 1) > MAX_VISITS:
        raise ValueError("Portfolio exceeds its quote-visit budget.")
    if spec.policy and parse_timestamp(spec.policy.frozen_before) >= signature[0][0]:
        raise ValueError("A routing policy must declare a freeze strictly before every joint test window.")

    def execute(policy):
        outcomes, periods = [], []
        for index, bounds in enumerate(signature):
            sleeves = [(allocation.strategy_id, item.folds[index], item.request, allocation)
                       for allocation, item in members]
            marks, diagnostics = joint_fold(sleeves, profile, spec.balance, policy=policy)
            outcomes.append(diagnostics)
            periods.append((bounds, marks, spec.balance))
        fills = sum(fold["entry_fills"] for fold in outcomes)
        attempted = sum(fold["entry_requests"] + fold["isolated_size_rejections"] for fold in outcomes)
        feasibility = Decimal(fills) / attempted if attempted else None
        rejections = []
        if not fills or feasibility < spec.gates.min_feasibility:
            rejections.append("joint_execution_infeasible")
        if any(fold["liquidated"] or fold["depleted"] for fold in outcomes):
            rejections.append("joint_capital_breach")
        if max(fold["drawdown"] for fold in outcomes) > spec.gates.max_drawdown:
            rejections.append("joint_drawdown")
        if any(not item.row["eligible"] for _, item in members):
            rejections.append("component_governance_gate")
        return {"folds": outcomes, "returns": net_returns(periods, profile.max_quote_gap_seconds * 1_000_000), "execution_feasibility": feasibility,
                "rejections": rejections, "feasible_in_replay": "joint_execution_infeasible" not in rejections,
                "eligible_for_paper_testing": False,
                "portfolio_gate": "Joint probabilistic risk and independent policy approval are not established."}

    result["static"] = execute(None)
    if spec.policy:
        result["routing_diagnostic"] = execute(spec.policy)
        result["policy_status"] = "diagnostic_only_independent_approval_required"
    result["synthetic"] = reference.row["synthetic"]
    result["unallocated_capital_weight"] = 1 - sum(allocation.capital_weight for allocation, _ in members)
    return result
