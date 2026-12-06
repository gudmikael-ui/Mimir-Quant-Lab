"""Drive Phase 2B's ledger with completed-candle decisions."""

from decimal import Context, Decimal, ROUND_DOWN, ROUND_UP, localcontext
from hashlib import sha256
import json
from pathlib import Path

import tzdata
from pydantic import ValidationError

from core.data.quote_import import iso_utc
from core.data.quote_store import QuoteStore
from core.execution import engine as execution_implementation, models as execution_models, tape as execution_tape
from core.execution.engine import BPS, DAY_US, ZERO, ExecutionLedger, wire
from core.execution.models import MAX_ACTIONS, PROFILES, Cancellation, Submission
from core.execution.tape import ExecutionError, Quote, check_budget, load_tape
from core.research import analytics, indicators, schema, signals
from core.research.analytics import summarize
from core.research.schema import RESEARCH_VERSION, ResearchRequest
from core.research.signals import Signals, matches, session_open

MONEY_PRICE = Decimal("0.00000001")
def source_digest(*paths: str) -> str:
    return sha256(b"".join(sha256(Path(path).read_bytes()).digest() for path in paths)).hexdigest()


ENGINE_SHA256 = source_digest(execution_implementation.__file__, execution_models.__file__, execution_tape.__file__)
RESEARCH_SHA256 = source_digest(__file__, analytics.__file__, indicators.__file__, schema.__file__, signals.__file__)


def digest(value) -> str:
    return sha256(json.dumps(wire(value), sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode()).hexdigest()


class ResearchRun:
    def __init__(self, request, ledger, delay=0):
        self.spec = request.strategy
        self.ledger = ledger
        self.profile = ledger.profile
        self.balance = request.initial_balance
        self.signals = Signals(self.spec)
        self.actions = []
        self.skips = []
        self.risk_events = []
        self.day = None
        self.day_equity = ZERO
        self.halted = False
        self.sequence = 0
        self.elapsed = 0
        self.risk_by_position = {}
        self.delay = delay
        self.event = 0
        self.delayed = []

    def emit(self, action, quote, candle_end=None):
        if len(self.actions) >= MAX_ACTIONS:
            raise ExecutionError("Research exceeded 200 actions. Shorten the window or lower signal frequency.")
        self.actions.append({**action.model_dump(), "completed_candle_end_us": candle_end})
        if self.delay:
            self.delayed.append((self.event + self.delay, action))
        else:
            self.ledger.observe(action, quote)

    def deliver(self, quote):
        while self.delayed and self.delayed[0][0] == self.event:
            _, action = self.delayed.pop(0)
            self.ledger.observe(action, quote)

    def cancel(self, quote, order_id):
        if order_id not in self.ledger.cancellations:
            self.emit(Cancellation(action="cancel", at=iso_utc(quote.ts), sequence=quote.seq, order_id=order_id), quote)

    def close(self, quote: Quote, candle_end=None):
        for key, order in self.ledger.orders.items():
            if order.status == "pending" and not order.request.reduce_position:
                self.cancel(quote, key)
        for key, position in self.ledger.positions.items():
            if any(order.status == "pending" and order.request.reduce_position == key
                   for order in self.ledger.orders.values()):
                continue
            self.sequence += 1
            action = Submission(action="submit", at=iso_utc(quote.ts), sequence=quote.seq,
                                order_id=f"exit-{self.sequence}", side="sell" if self.spec.side == "buy" else "buy",
                                order_type="market", lots=wire(position.lots), reduce_position=key)
            self.emit(action, quote, candle_end)

    def open(self, quote, candle_end, values, account):
        risk = self.spec.risk
        long = self.spec.side == "buy"
        mark = quote.ask if long else quote.bid
        sign = 1 if long else -1
        buffer = risk.stop_distance
        if risk.stop != "fixed":
            indicator = values.get((risk.stop_indicator, "value"))
            if indicator is None:
                return "stop_warmup"
            buffer = (indicator * buffer if risk.stop == "atr" else sign * (mark - indicator) + buffer)
        buffer = buffer.quantize(MONEY_PRICE, rounding=ROUND_UP)
        stop = mark - sign * buffer
        take = mark + sign * (buffer * risk.reward_to_risk).quantize(MONEY_PRICE, rounding=ROUND_UP)
        if buffer <= 0 or min(stop, take) <= 0:
            return "invalid_stop_or_target"
        equity = account["equity"]
        budget = equity * risk.amount if risk.sizing == "fractional" else risk.amount
        slip = self.profile.slippage_usd
        quote_gap = quote.ask - quote.bid
        contract = self.profile.contract_size * self.profile.account_per_usd
        fee_rate = self.profile.commission_bps / BPS
        # Cap at decision prices. The canonical ledger rechecks actual fill margin and exposure.
        reference = quote.ask + slip
        loss_per_lot = contract * (max(buffer, quote_gap) + 2 * slip + (reference + stop + slip) * fee_rate)
        fixed_fee = 2 * self.profile.commission_per_fill + self.ledger.quantum
        cap = (equity * risk.max_exposure_fraction) / (reference * contract)
        rate = max(self.profile.initial_margin_rate, Decimal(1) / self.profile.leverage)
        margin_cap = (account["free_margin"] - self.profile.commission_per_fill - 2 * self.ledger.quantum) / (
            contract * (reference * (rate + fee_rate) + quote_gap + slip)
        )
        raw = min(cap, (budget - fixed_fee) / loss_per_lot, Decimal("999999999999"))
        if raw < self.profile.min_lots:
            return "below_minimum_risk_or_exposure"
        if margin_cap < self.profile.min_lots:
            return "insufficient_margin_for_minimum"
        step = self.profile.lot_step
        lots = (min(raw, margin_cap) / step).to_integral_value(rounding=ROUND_DOWN) * step
        self.sequence += 1
        key = f"entry-{self.sequence}"
        try:
            action = Submission(action="submit", at=iso_utc(quote.ts), sequence=quote.seq,
                                order_id=key, side=self.spec.side, order_type="market",
                                lots=wire(lots), stop_loss=wire(stop), take_profit=wire(take))
        except ValidationError:
            return "order_outside_engine_bounds"
        self.risk_by_position[key] = {"lots": lots, "planned_risk": lots * loss_per_lot + fixed_fee}
        self.emit(action, quote, candle_end)
        return None

    def observe(self, quote, previous, prior_equity, account, had_position):
        day = quote.ts // DAY_US
        if day != self.day:
            self.day = day
            self.day_equity = prior_equity if previous else self.balance
            self.halted = False
        if not self.halted and account["equity"] <= self.day_equity * (1 - self.spec.risk.daily_loss_fraction):
            self.halted = True
            self.risk_events.append({"kind": "daily_loss_limit", "ts_us": quote.ts, "sequence": quote.seq,
                                     "reference_equity": self.day_equity, "equity": account["equity"]})
        holding = bool(self.ledger.positions) and had_position
        if not holding:
            self.elapsed = 0
        result = self.signals.push(quote, self.elapsed + 1 if holding else 0)
        if self.ledger.liquidated:
            return
        if self.halted:
            self.delayed = [(event, action) for event, action in self.delayed
                            if not isinstance(action, Submission) or action.reduce_position]
            if not self.delayed:
                self.close(quote)
            return
        if result is None or self.delayed:
            return
        candle_end, values, before = result
        if self.ledger.positions:
            if holding:
                self.elapsed += 1
            if self.spec.exit and all(matches(rule, values, before) for rule in self.spec.exit):
                self.close(quote, candle_end)
            return
        if any(order.status == "pending" for order in self.ledger.orders.values()):
            return
        if (session_open(self.spec.session, quote.ts) and all(matches(rule, values, before) for rule in self.spec.entry)):
            reason = self.open(quote, candle_end, values, account)
            if reason:
                self.skips.append({"ts_us": quote.ts, "sequence": quote.seq, "reason": reason})


def run_research(store: QuoteStore, request: ResearchRequest):
    with localcontext(Context(prec=80)):
        return _run(store, request)


def _run(store, request):
    profile = PROFILES[request.profile] if isinstance(request.profile, str) else request.profile
    data, tape = load_tape(store, request, profile)
    ledger, research, marks = evaluate_tape(request, profile, tape)
    strategy = request.strategy.model_dump()

    manifest = wire({**request.model_dump(), "profile": profile.model_dump(),
                     "start": iso_utc(tape[0].ts), "end": iso_utc(tape[-1].ts)})
    metrics, trades, daily = summarize(ledger, marks, research.risk_by_position, request.initial_balance)
    output = wire({
        "version": RESEARCH_VERSION, "manifest": manifest,
        "strategy_sha256": digest(strategy),
        "engine_sha256": ENGINE_SHA256, "research_sha256": RESEARCH_SHA256,
        "timezone_database": tzdata.__version__,
        "configuration_sha256": digest({**{key: value for key, value in manifest.items() if key != "strategy"},
                                         "timezone_database": tzdata.__version__}),
        "dataset_sha256": request.snapshot_sha256,
        "data": {"instrument": data["instrument"], "source": data["source"], "venue": data["venue"],
                 "synthetic": data["synthetic"], "quote_events": len(tape),
                 "missing_minute_buckets": research.signals.missing_minutes,
                 "missing_minute_gap_events": research.signals.gap_events},
        "metrics": metrics, "trades": trades, "ledger": ledger.ledger, "equity": marks,
        "daily_returns": daily, "decisions": research.actions, "skips": research.skips,
        "risk_events": research.risk_events,
        "final": {**ledger.account(tape[-1]), "open_positions": len(ledger.positions),
                  "pending_orders": [key for key, order in ledger.orders.items() if order.status == "pending"],
                  "queued_cancellations": ledger.cancellations,
                  "liquidated": ledger.liquidated},
    })
    return {**output, "result_sha256": digest(output)}


def evaluate_tape(request, profile, tape, *, warmup=(), delay=0):
    """Independent flat-account evaluation, optionally seeded by earlier quote observations."""
    ledger = ExecutionLedger(profile, request.initial_balance, exposure_limit=request.strategy.risk.max_exposure_fraction)
    research = ResearchRun(request, ledger, delay)
    for index, quote in enumerate(warmup):
        if index % 128 == 0:
            check_budget()
        research.signals.push(quote, 0)
    marks = []
    previous = None
    prior_equity = request.initial_balance
    for index, quote in enumerate(tape):
        if index % 128 == 0:
            check_budget()
        had_position = bool(ledger.positions)
        ledger.process(quote, previous)
        account = ledger.account(quote)
        research.event = index
        research.observe(quote, previous, prior_equity, account, had_position)
        research.deliver(quote)
        gross = ledger.value(sum((position.lots for position in ledger.positions.values()), ZERO), quote.ask)
        marks.append({"ts_us": quote.ts, "sequence": quote.seq, "equity": account["equity"],
                      "balance": account["balance"], "gross_exposure": gross})
        previous, prior_equity = quote, account["equity"]
    return ledger, research, marks
