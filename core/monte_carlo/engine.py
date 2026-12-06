"""Deterministic, vectorized trade-ledger approximation."""

from dataclasses import dataclass

import numpy as np

from core.execution.models import PROFILES
from core.execution.tape import check_budget

CHUNK = 1_000
FAN_POINTS = 25
FIELDS = ("terminal", "drawdown", "streak", "underwater", "recovery", "unrecovered",
          "target", "depleted", "liquidated", "rejected", "executed", "first_target",
          "first_depletion", "first_liquidation")


@dataclass
class Observations:
    entry: np.ndarray
    gross: np.ndarray
    risk: np.ndarray
    adverse: np.ndarray
    spread: np.ndarray
    financing: np.ndarray
    delays: np.ndarray
    segments: list
    labels: np.ndarray

    @classmethod
    def from_samples(cls, samples):
        def column(name):
            return np.asarray([float(getattr(sample, name)) for sample in samples], dtype=np.float64)

        segments = []
        names = set()
        for index, sample in enumerate(samples):
            if not segments or samples[segments[-1][0]].segment != sample.segment:
                if sample.segment in names:
                    raise ValueError("Source segments must be contiguous.")
                segments.append((index, index + 1))
                names.add(sample.segment)
            else:
                segments[-1] = (segments[-1][0], index + 1)
        delays = np.full((len(samples), 5), np.nan)
        for i, sample in enumerate(samples):
            for delay, delta in enumerate(sample.delay_delta_usd):
                if delta is not None:
                    delays[i, delay] = float(delta)
        return cls(*(column(name) for name in ("entry_usd", "gross_usd", "risk_usd", "adverse_usd",
                                               "spread_usd", "financing_usd")),
                   delays, segments, np.asarray([sample.regime for sample in samples]))


def validate_sample(spec, data):
    size = len(data.entry)
    if size < spec.min_trades:
        raise ValueError(f"Insufficient sample: {size} closed trades, {spec.min_trades} required.")
    if spec.method == "permutation" and spec.horizon != size:
        raise ValueError("Permutation requires the horizon to equal the closed-trade count.")
    if spec.method == "moving_block" and any(end - start < spec.block_length for start, end in data.segments):
        raise ValueError("Each source segment must contain a full moving block.")
    if spec.method == "stationary" and not any(end - start >= spec.block_length for start, end in data.segments):
        raise ValueError("Stationary blocks need at least one segment as long as the mean block length.")
    if spec.method == "regime":
        labels, counts = np.unique(data.labels, return_counts=True)
        if len(labels) < 2 or np.any(counts < 2) or any(label in {"warmup", "unknown"} for label in labels):
            raise ValueError("Regime resampling needs at least two known regimes and two trades in every regime.")
    for scenario in spec.scenarios:
        profile = PROFILES[scenario.profile] if isinstance(scenario.profile, str) else scenario.profile
        quantum = 10 ** profile.currency_decimals
        if scenario.balance * quantum % 1:
            raise ValueError(f"{scenario.name}: starting balance exceeds account currency precision.")
        delay = scenario.stress.delay_events
        if delay and not np.isfinite(data.delays[:, delay - 1]).all():
            raise ValueError(f"{scenario.name}: delay quotes are unavailable for at least one source trade.")
        if scenario.stress.loss_cluster and not np.any(data.gross < 0):
            raise ValueError("Explicit loss clustering needs historical gross losses.")


def sample_indices(method, data, count, horizon, block, rng):
    size = len(data.entry)
    if method == "permutation":
        return rng.permuted(np.broadcast_to(np.arange(size, dtype=np.int32), (count, size)), axis=1)
    if method == "bootstrap":
        return rng.integers(size, size=(count, horizon), dtype=np.int32)
    result = np.empty((count, horizon), dtype=np.int32)
    if method == "regime":
        pools = {key: np.flatnonzero(data.labels == key) for key in np.unique(data.labels)}
        for step in range(horizon):
            result[:, step] = rng.choice(pools[data.labels[step % size]], size=count)
    elif method == "moving_block":
        starts = np.concatenate([np.arange(left, right - block + 1) for left, right in data.segments
                                 if right - left >= block])
        for step in range(0, horizon, block):
            length = min(block, horizon - step)
            result[:, step:step + length] = rng.choice(starts, size=count)[:, None] + np.arange(length)
    else:
        successor = np.arange(1, size + 1)
        for start, end in data.segments:
            successor[end - 1] = start
        result[:, 0] = rng.integers(size, size=count)
        for step in range(1, horizon):
            restart = rng.random(count) < 1 / block
            result[:, step] = np.where(restart, rng.integers(size, size=count), successor[result[:, step - 1]])
    return result


def fan_steps(horizon):
    return sorted({step * horizon // min(FAN_POINTS - 1, horizon)
                   for step in range(min(FAN_POINTS - 1, horizon) + 1)})


def simulate(spec, data, offset):
    count = min(CHUNK, spec.paths - offset)
    generator = np.random.Generator(np.random.PCG64(np.random.SeedSequence([spec.seed, offset // CHUNK, 0])))
    indices = sample_indices(spec.method, data, count, spec.horizon, spec.block_length, generator)
    return np.stack([capital_paths(scenario, data, indices, spec, offset) for scenario in spec.scenarios], axis=0)


def capital_paths(scenario, data, indices, spec, offset):
    profile = PROFILES[scenario.profile] if isinstance(scenario.profile, str) else scenario.profile
    stress = scenario.stress
    count, horizon = indices.shape
    start = float(scenario.balance)
    floor = float(scenario.depletion_floor)
    target = float(scenario.target) if scenario.target else np.inf
    step_lots = float(profile.lot_step)
    min_lots = float(profile.min_lots)
    contract = float(profile.contract_size)
    fx = float(profile.account_per_usd)
    quantum = 10 ** profile.currency_decimals
    initial_margin = max(1 / float(profile.leverage), float(profile.initial_margin_rate))
    maintenance = float(profile.maintenance_margin_rate)
    fee_rate = float(profile.commission_bps) * float(stress.commission) / 10_000
    fixed_fee = float(profile.commission_per_fill) * float(stress.commission)
    slip = float(stress.extra_slippage_usd + profile.slippage_usd)
    cash = np.full(count, start)
    peak = cash.copy()
    drawdown = np.zeros(count)
    streak = np.zeros(count)
    longest = np.zeros(count)
    underwater = np.zeros(count)
    duration = np.zeros(count)
    recovery = np.zeros(count)
    rejected = np.zeros(count)
    executed = np.zeros(count)
    depleted = np.zeros(count, dtype=bool)
    liquidated = np.zeros(count, dtype=bool)
    last_loss = np.zeros(count, dtype=bool)
    target_time = np.full(count, 0.0 if start >= target else -1.0)
    depletion_time = np.full(count, -1.0)
    liquidation_time = np.full(count, -1.0)
    steps = fan_steps(horizon)
    fan = np.empty((count, len(steps)))
    fan[:, 0] = cash
    checkpoint = 1
    cluster = float(stress.loss_cluster)
    loss_pool = np.flatnonzero(data.gross < 0)
    cluster_rng = np.random.Generator(np.random.PCG64(np.random.SeedSequence([spec.seed, offset // CHUNK, 1])))

    def money(values):
        return np.rint(values * quantum) / quantum

    def ceil_money(values):
        return np.ceil(np.nextafter(values * quantum, -np.inf)) / quantum

    for i in range(horizon):
        if i % 32 == 0:
            check_budget()
        observation = indices[:, i]
        if cluster:
            observation = np.where(last_loss & (cluster_rng.random(count) < cluster),
                                   cluster_rng.choice(loss_pool, size=count), observation)
        entry = data.entry[observation]
        spread = data.spread[observation]
        extra_spread = spread * (float(stress.spread) - 1)
        stop_risk = data.risk[observation]
        gross = data.gross[observation].copy()
        if stress.delay_events:
            gross += data.delays[observation, stress.delay_events - 1]
        gap = np.where(gross < 0, float(stress.loss_gap_usd), 0.0)
        friction = extra_spread + 2 * slip
        gross -= friction + gap + float(stress.expectancy_drag_r) * stop_risk
        intended = (np.full(count, float(scenario.risk)) if scenario.sizing == "fixed" else
                    (np.maximum(cash, 0) if scenario.compounding else np.full(count, start)) * float(scenario.risk))
        risk_per_lot = (stop_risk + friction + 2 * entry * fee_rate) * fx * contract
        capacity = np.minimum(np.maximum(intended - 2 * fixed_fee, 0) / risk_per_lot, 1e12)
        units = np.floor(np.nextafter(capacity / step_lots, np.inf)) * step_lots * contract
        lots = units / contract
        # Bounded proxy based on observed position notional, distinct from canonical quote execution.
        notional = (entry + slip + extra_spread / 2) * units * fx
        open_fee = money(notional * fee_rate + fixed_fee)
        financing = money(data.financing[observation] * float(stress.financing) * units * fx)
        base_open = ~(depleted | liquidated) & (intended > 0)
        needed = ceil_money(notional * initial_margin) + open_fee + ceil_money((spread + extra_spread + slip) * units * fx)
        active = base_open & (lots >= np.nextafter(min_lots, -np.inf)) & (cash >= needed)
        rejected += base_open & ~active
        executed += active
        loss_at_mark = np.maximum(data.adverse[observation] + friction + gap, -gross)
        adverse = money(loss_at_mark * units * fx) + open_fee + financing
        breach = active & (cash - adverse <= ceil_money(notional * maintenance))
        # Price at the worst observed mark is a conservative proxy, not a first-touch exit estimate.
        normal_change = money(gross * units * fx) - open_fee * 2 - financing
        pnl = np.where(active, np.where(breach, -adverse - open_fee, normal_change), 0)
        drawdown = np.maximum(drawdown, (peak - np.where(active, cash - adverse, cash)) / peak)
        cash = money(cash + pnl)
        drawdown = np.maximum(drawdown, (peak - cash) / peak)
        peak = np.maximum(peak, cash)
        below = cash < peak
        underwater += below
        recovery = np.maximum(recovery, np.where(~below, duration, 0))
        duration = np.where(below, duration + 1, 0)
        last_loss = active & (pnl < 0)
        streak = np.where(last_loss, streak + 1, np.where(active, 0, streak))
        longest = np.maximum(longest, streak)
        new_depletion = ~depleted & (cash <= floor)
        depletion_time = np.where(new_depletion, i + 1, depletion_time)
        depleted |= new_depletion
        liquidation_time = np.where(breach, i + 1, liquidation_time)
        liquidated |= breach
        target_time = np.where((target_time < 0) & (cash >= target), i + 1, target_time)
        if checkpoint < len(steps) and i + 1 == steps[checkpoint]:
            fan[:, checkpoint] = cash
            checkpoint += 1

    return np.column_stack((cash, drawdown, longest, underwater, recovery, duration,
                            target_time >= 0, depleted, liquidated, rejected, executed,
                            target_time, depletion_time, liquidation_time, fan))
