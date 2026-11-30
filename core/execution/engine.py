"""Authoritative quote-event execution for offline research."""

from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass, field
from decimal import Context, Decimal, ROUND_CEILING, ROUND_HALF_EVEN, localcontext
from hashlib import sha256
import json

from core.data.quote_import import iso_utc, parse_timestamp
from core.data.quote_store import QuoteStore
from core.execution.models import ENGINE_VERSION, BrokerProfile, Cancellation, ExecutionRequest, PROFILES, Submission
from core.execution.tape import ExecutionError, Quote, check_budget, load_tape

MAX_LEDGER_ENTRIES = 10_000
MAX_OPEN_TRANCHES = 512
ZERO = Decimal(0)
BPS = Decimal(10_000)
DAY_US = 86_400_000_000


@dataclass
class Order:
    request: Submission
    remaining: Decimal
    reservation_price: Decimal
    status: str = "pending"
    triggered: bool = False


@dataclass
class Tranche:
    lots: Decimal
    price: Decimal


@dataclass
class Position:
    entry: Submission
    tranches: list[Tranche] = field(default_factory=list)
    stop_triggered: bool = False

    @property
    def lots(self) -> Decimal:
        return sum((tranche.lots for tranche in self.tranches), ZERO)


class ExecutionLedger:
    def __init__(self, profile: BrokerProfile, initial_balance: Decimal, *, exposure_limit: Decimal | None = None):
        self.profile = profile
        self.quantum = Decimal(10) ** -profile.currency_decimals
        if initial_balance != self.money(initial_balance):
            raise ExecutionError("Starting balance exceeds account-currency precision.")
        self.cash = initial_balance
        self.exposure_limit = exposure_limit
        self.positions: dict[str, Position] = {}
        self.orders: dict[str, Order] = {}
        self.ledger: list[dict] = []
        self.liquidated = False
        self.realized = ZERO
        self.commissions = ZERO
        self.financing = ZERO
        self.cancellations: list[str] = []
        self.pending_reserves: dict[str, Decimal] = {}
        self.reserved_total = ZERO

    def money(self, value: Decimal) -> Decimal:
        return value.quantize(self.quantum, rounding=ROUND_HALF_EVEN)

    def ceiling(self, value: Decimal) -> Decimal:
        return value.quantize(self.quantum, rounding=ROUND_CEILING)

    def value(self, lots: Decimal, price: Decimal) -> Decimal:
        return lots * self.profile.contract_size * price * self.profile.account_per_usd

    def margin(self, lots: Decimal, price: Decimal) -> Decimal:
        value = self.value(lots, price)
        return self.ceiling(max(value / self.profile.leverage, value * self.profile.initial_margin_rate))

    def commission(self, lots: Decimal, price: Decimal) -> Decimal:
        return self.money(self.value(lots, price) * self.profile.commission_bps / BPS
                          + self.profile.commission_per_fill)

    def reserve(self, order_id: str, amount: Decimal = ZERO):
        self.reserved_total -= self.pending_reserves.pop(order_id, ZERO)
        if amount:
            self.pending_reserves[order_id] = amount
            self.reserved_total += amount

    def unrounded_pnl(self, position: Position, lots: Decimal, entry: Decimal, exit: Decimal) -> Decimal:
        change = exit - entry if position.entry.side == "buy" else entry - exit
        return self.value(lots, change)

    def account(self, quote: Quote) -> dict:
        unrealized = ZERO
        used = ZERO
        total_lots = ZERO
        for position in self.positions.values():
            mark = quote.bid if position.entry.side == "buy" else quote.ask
            for tranche in position.tranches:
                unrealized += self.unrounded_pnl(position, tranche.lots, tranche.price, mark)
                used += self.margin(tranche.lots, tranche.price)
                total_lots += tranche.lots
        unrealized = self.money(unrealized)
        equity = self.cash + unrealized
        maintenance = self.ceiling(self.value(total_lots, quote.ask) * self.profile.maintenance_margin_rate)
        return {"balance": self.cash, "unrealized_pnl": unrealized, "equity": equity, "used_margin": used,
                "reserved_margin": self.reserved_total, "free_margin": equity - used - self.reserved_total,
                "maintenance_margin": maintenance}

    def record(self, quote: Quote, kind: str, **fields):
        if len(self.ledger) >= MAX_LEDGER_ENTRIES:
            raise ExecutionError("Ledger exceeds 10,000 entries. Use a smaller window or plan.")
        self.ledger.append({"ts_us": quote.ts, "sequence": quote.seq, "kind": kind, **fields, **self.account(quote)})

    def cancel(self, order_id: str, quote: Quote, reason: str, *, explicit: bool = False):
        order = self.orders.get(order_id)
        if order is not None and order.status == "pending":
            order.status = "cancelled"
            self.reserve(order_id)
            self.record(quote, "cancel", order_id=order_id, reason=reason, remaining_lots=order.remaining)
        elif explicit:
            self.record(quote, "cancel_ignored", order_id=order_id, reason="not_pending")

    def submit(self, action: Submission, quote: Quote):
        executable = quote.ask if action.side == "buy" else quote.bid
        reference = action.price if action.price is not None else executable
        order = Order(action, action.lots, max(quote.ask, reference) + self.profile.slippage_usd)
        self.orders[action.order_id] = order
        reason = None
        if self.liquidated:
            reason = "liquidated_account"
        elif action.reduce_position:
            target = self.positions.get(action.reduce_position)
            if target is None or target.entry.side == action.side:
                reason = "no_opposing_position"
        elif action.lots < self.profile.min_lots:
            reason = "below_minimum_lots"
        else:
            signed = 1 if action.side == "buy" else -1
            if ((action.stop_loss is not None and signed * (reference - action.stop_loss) <= 0)
                    or (action.take_profit is not None and signed * (action.take_profit - reference) <= 0)):
                reason = "invalid_protection"
            else:
                cost = self.reservation_cost(order)
                if self.account(quote)["free_margin"] < cost:
                    reason = "insufficient_initial_margin"
                else:
                    self.reserve(action.order_id, cost)
        if reason:
            order.status = "rejected"
            self.record(quote, "reject", order_id=action.order_id, reason=reason)
        else:
            self.record(quote, "submit", order_id=action.order_id, lots=action.lots)

    def reservation_cost(self, order: Order) -> Decimal:
        if order.remaining == 0:
            return ZERO
        return self.margin(order.remaining, order.reservation_price) + self.commission(
            order.remaining, order.reservation_price,
        )

    def price(self, quote: Quote, side: str, limit: Decimal | None = None) -> Decimal:
        if side == "buy":
            price = quote.ask + self.profile.slippage_usd
            price = min(price, limit) if limit is not None else price
        else:
            price = quote.bid - self.profile.slippage_usd
            price = max(price, limit) if limit is not None else price
        if price <= 0:
            raise ExecutionError("Slippage would make an execution price nonpositive.")
        return price

    def close(self, position_id: str, lots: Decimal, price: Decimal, quote: Quote,
              reason: str, order_id: str | None = None, remaining_order_lots: Decimal | None = None):
        position = self.positions[position_id]
        remaining = lots
        pnl = ZERO
        retained = []
        for tranche in position.tranches:
            closed = min(remaining, tranche.lots)
            pnl += self.unrounded_pnl(position, closed, tranche.price, price)
            remaining -= closed
            if tranche.lots > closed:
                retained.append(Tranche(tranche.lots - closed, tranche.price))
        if remaining:
            raise ExecutionError("Close would exceed the position quantity.")
        pnl = self.money(pnl)
        fee = self.commission(lots, price)
        self.realized += pnl
        self.commissions += fee
        self.cash += pnl - fee
        position.tranches = retained
        if not retained:
            del self.positions[position_id]
        self.record(quote, "exit", order_id=order_id, position_id=position_id, reason=reason,
                    lots=lots, price_usd=price, gross_pnl=pnl, commission=fee,
                    remaining_order_lots=remaining_order_lots)
        if not retained:
            self.cancel(position_id, quote, "position_closed")

    def liquidate_if_needed(self, quote: Quote) -> bool:
        if self.liquidated:
            return True
        if not self.positions:
            return False
        account = self.account(quote)
        if account["equity"] > account["maintenance_margin"]:
            return False
        self.liquidated = True
        self.record(quote, "liquidation")
        for order_id in self.orders:
            self.cancel(order_id, quote, "liquidation")
        for position_id, position in list(self.positions.items()):
            side = "sell" if position.entry.side == "buy" else "buy"
            self.close(position_id, position.lots, self.price(quote, side), quote, "liquidation")
        return True

    def finance(self, previous: Quote, quote: Quote):
        nights = quote.ts // DAY_US - previous.ts // DAY_US
        if not nights:
            return
        for position_id, position in self.positions.items():
            rate = self.profile.long_financing_bps if position.entry.side == "buy" else self.profile.short_financing_bps
            fee = nights * self.money(self.value(position.lots, previous.ask) * rate / BPS)
            if fee:
                self.cash -= fee
                self.financing += fee
                self.record(quote, "financing", position_id=position_id, nights=nights, financing=fee)

    def protect(self, quote: Quote, capacity: Decimal, *, stop: bool) -> Decimal:
        reason = "stop_loss" if stop else "take_profit"
        for position_id, position in list(self.positions.items()):
            long = position.entry.side == "buy"
            mark = quote.bid if long else quote.ask
            crossed = False
            trigger = position.entry.stop_loss if stop else position.entry.take_profit
            if trigger is not None:
                crossed = (mark <= trigger if long else mark >= trigger) if stop else (
                    mark >= trigger if long else mark <= trigger
                )
            if stop and crossed:
                position.stop_triggered = True
            if not ((stop and position.stop_triggered) or (not stop and crossed and not position.stop_triggered)):
                continue
            self.cancel(position_id, quote, reason)
            lots = min(position.lots, capacity)
            if not lots:
                continue
            self.close(position_id, lots, self.price(quote, "sell" if long else "buy", None if stop else trigger),
                       quote, reason)
            capacity -= lots
            if self.liquidate_if_needed(quote):
                break
        return capacity

    def order_is_eligible(self, order: Order, quote: Quote) -> bool:
        request = order.request
        if request.order_type == "market":
            return True
        buy = request.side == "buy"
        if request.order_type == "limit":
            return quote.ask <= request.price if buy else quote.bid >= request.price
        if not order.triggered:
            order.triggered = quote.ask >= request.price if buy else quote.bid <= request.price
            if order.triggered:
                self.record(quote, "trigger", order_id=request.order_id)
        return order.triggered

    def match(self, quote: Quote, capacity: Decimal, *, reduce: bool) -> Decimal:
        for order_id, order in self.orders.items():
            req = order.request
            if order.status != "pending" or bool(req.reduce_position) != reduce:
                continue
            target = self.positions.get(req.reduce_position) if reduce else None
            if reduce and target is None:
                self.cancel(order_id, quote, "position_closed")
                continue
            # Trigger stops even when the modeled capacity for this event is spent.
            if not self.order_is_eligible(order, quote) or not capacity:
                continue
            lots = min(order.remaining, capacity, target.lots if target else order.remaining)
            price = self.price(quote, req.side, req.price if req.order_type == "limit" else None)
            if target:
                order.remaining -= lots
                if not order.remaining:
                    order.status = "filled"
                self.close(req.reduce_position, lots, price, quote, "order", order_id, order.remaining)
                if req.reduce_position not in self.positions:
                    self.cancel(order_id, quote, "position_closed")
            else:
                account = self.account(quote)
                remainder = order.remaining - lots
                new_reserve = self.reservation_cost(Order(req, remainder, order.reservation_price))
                fee = self.commission(lots, price)
                mark = quote.bid if req.side == "buy" else quote.ask
                unrealized_change = self.value(lots, mark - price if req.side == "buy" else price - mark)
                # Reserve the rounded-up incremental mark loss at entry.
                equity_hit = self.ceiling(-unrealized_change)
                available = account["free_margin"] + self.pending_reserves.get(order_id, ZERO)
                if available < self.margin(lots, price) + new_reserve + fee + equity_hit:
                    self.cancel(order_id, quote, "insufficient_fill_margin")
                    continue
                if self.exposure_limit is not None:
                    total_lots = lots + sum((pos.lots for pos in self.positions.values()), ZERO)
                    risk_equity = account["equity"] - equity_hit - fee
                    if self.value(total_lots, max(quote.ask, price)) > self.exposure_limit * risk_equity:
                        self.cancel(order_id, quote, "exposure_limit")
                        continue
                if sum(len(pos.tranches) for pos in self.positions.values()) >= MAX_OPEN_TRANCHES:
                    raise ExecutionError("Execution exceeds 512 open fill tranches.")
                self.cash -= fee
                self.commissions += fee
                position = self.positions.setdefault(order_id, Position(req))
                position.tranches.append(Tranche(lots, price))
                order.remaining = remainder
                self.reserve(order_id, new_reserve)
                if not remainder:
                    order.status = "filled"
                self.record(quote, "entry", order_id=order_id, position_id=order_id, side=req.side,
                            lots=lots, price_usd=price, commission=fee, remaining_order_lots=remainder)
            capacity -= lots
            if self.liquidate_if_needed(quote):
                break
        return capacity

    def observe(self, action: Submission | Cancellation, quote: Quote):
        if isinstance(action, Cancellation):
            self.cancellations.append(action.order_id)
            self.record(quote, "cancel_requested", order_id=action.order_id)
        else:
            self.submit(action, quote)

    def process(self, quote: Quote, previous: Quote | None):
        for order_id in self.cancellations:
            self.cancel(order_id, quote, "requested", explicit=True)
        self.cancellations.clear()
        if previous is not None:
            self.finance(previous, quote)
        if self.liquidate_if_needed(quote):
            return
        capacity = self.profile.max_fill_lots_per_quote or Decimal("Infinity")
        capacity = self.protect(quote, capacity, stop=True)
        if self.liquidated:
            return
        capacity = self.protect(quote, capacity, stop=False)
        if self.liquidated:
            return
        capacity = self.match(quote, capacity, reduce=True)
        if not self.liquidated:
            self.match(quote, capacity, reduce=False)


def wire(value):
    if isinstance(value, Decimal):
        if not value:
            return "0"
        result = format(value, "f")
        return result.rstrip("0").rstrip(".") if "." in result else result
    if isinstance(value, dict):
        return {key: wire(item) for key, item in value.items()}
    if isinstance(value, (list, tuple)):
        return [wire(item) for item in value]
    return value


def run_execution(store: QuoteStore, request: ExecutionRequest) -> dict:
    with localcontext(Context(prec=80, rounding=ROUND_HALF_EVEN)):
        return _run(store, request)


def _run(store: QuoteStore, request: ExecutionRequest) -> dict:
    profile = PROFILES[request.profile] if isinstance(request.profile, str) else request.profile
    data, tape = load_tape(store, request, profile)
    event_keys = {quote.key for quote in tape}
    actions_by_event = defaultdict(list)
    identifiers = set()
    for action in request.actions:
        key = parse_timestamp(action.at), action.sequence
        if key not in event_keys:
            raise ExecutionError("Every action must identify an observed quote event inside the execution window.")
        if isinstance(action, Submission):
            if action.order_id in identifiers or action.lots % profile.lot_step:
                raise ExecutionError("Submissions require unique order IDs and quantities aligned to lot_step.")
            identifiers.add(action.order_id)
        actions_by_event[key].append(action)
    ledger = ExecutionLedger(profile, request.initial_balance)
    previous = None
    for index, quote in enumerate(tape):
        if index % 128 == 0:
            check_budget()
        ledger.process(quote, previous)
        for action in actions_by_event[quote.key]:
            ledger.observe(action, quote)
        previous = quote
    manifest = wire({
        "engine_version": ENGINE_VERSION, "dataset_id": request.dataset_id,
        "snapshot_sha256": request.snapshot_sha256,
        "start": iso_utc(tape[0].ts), "end": iso_utc(tape[-1].ts), "profile": profile.model_dump(),
        "initial_balance": request.initial_balance,
        "actions": [{**action.model_dump(), "at": iso_utc(parse_timestamp(action.at))} for action in request.actions],
    })
    digest = sha256(json.dumps(manifest, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode()).hexdigest()
    return wire({
        "manifest": manifest, "settings_sha256": digest, "instrument": data["instrument"],
        "source": data["source"], "venue": data["venue"],
        "synthetic": data["synthetic"], "quote_events": len(tape), "ledger": ledger.ledger,
        "final": {**ledger.account(tape[-1]), "gross_realized_pnl": ledger.realized,
                  "commission_total": ledger.commissions, "financing_total": ledger.financing,
                  "liquidated": ledger.liquidated, "queued_cancellations": ledger.cancellations,
                  "positions": [{"position_id": key, "side": position.entry.side, "lots": position.lots,
                                 "tranches": [{"lots": t.lots, "entry_price_usd": t.price} for t in position.tranches]}
                                for key, position in ledger.positions.items()],
                  "orders": [{"order_id": key, "status": order.status, "remaining_lots": order.remaining}
                             for key, order in ledger.orders.items()]},
    })
