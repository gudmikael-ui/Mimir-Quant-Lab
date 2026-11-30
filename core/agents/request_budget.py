"""Shared by all provider attempts spawned by an authenticated API request."""

import asyncio
from contextvars import ContextVar
from threading import BoundedSemaphore, Lock
from time import monotonic


class RequestBudget:
    def __init__(self, seconds: float, calls: int = 32, output_tokens: int = 32_768, network_attempts: int = 24):
        self.deadline = monotonic() + seconds
        self.calls = calls
        self.output_tokens = output_tokens
        self.network_attempts = network_attempts
        self.lock = Lock()

    def remaining(self) -> float:
        return max(0, self.deadline - monotonic())

    def reserve_model_attempt(self, tokens: int, input_chars: int) -> float:
        with self.lock:
            remaining = self.remaining()
            if remaining <= 0 or self.calls <= 0 or self.output_tokens < tokens or input_chars > 128_000:
                raise RuntimeError("Request model budget exhausted. Use a smaller dataset or a simpler request.")
            self.calls -= 1
            self.output_tokens -= tokens
            return remaining


    def reserve_network_attempt(self) -> float:
        with self.lock:
            remaining = self.remaining()
            if remaining <= 0 or self.network_attempts <= 0:
                raise RuntimeError("Request research budget exhausted.")
            self.network_attempts -= 1
            return remaining


request_budget: ContextVar[RequestBudget | None] = ContextVar("request_budget", default=None)


_blocking_slots = BoundedSemaphore(4)


async def run_blocking(function, *args, **kwargs):
    """Keep the slot occupied until the underlying work actually finishes."""
    def work():
        budget = request_budget.get()
        if budget and budget.remaining() <= 0:
            raise TimeoutError("Request execution budget exceeded.")
        if not _blocking_slots.acquire(blocking=False):
            raise RuntimeError("All blocking execution slots are busy.")
        try:
            return function(*args, **kwargs)
        finally:
            _blocking_slots.release()

    return await asyncio.to_thread(work)
