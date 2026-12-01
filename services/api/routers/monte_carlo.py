"""Private Monte Carlo simulation lifecycle."""

from typing import Annotated

from fastapi import APIRouter, HTTPException, Path

from core.agents.request_budget import run_blocking
from core.data.quote_store import QuoteStore, market_data_root
from core.execution.models import StrictModel
from core.monte_carlo.schema import Hash, Simulation
from core.monte_carlo.store import MonteCarlo
from core.optimization.store import BusyError

router = APIRouter(prefix="/monte-carlo", tags=["ledger-risk-simulation"])


class SimulationKey(StrictModel):
    simulation_id: Hash


async def call(method, *args):
    try:
        simulator = MonteCarlo(QuoteStore(market_data_root()))
        return await run_blocking(getattr(simulator, method), *args)
    except BusyError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from None
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from None


@router.get("/history")
async def history():
    return await call("list")


@router.get("/{simulation_id}")
async def get(simulation_id: Annotated[str, Path(pattern=r"^[a-f0-9]{64}$")]):
    return await call("get", simulation_id)


@router.post("/start")
async def start(spec: Simulation):
    return await call("start", spec)


@router.post("/step")
async def step(body: SimulationKey):
    return await call("step", body.simulation_id)


@router.post("/pause")
async def pause(body: SimulationKey):
    return await call("pause", body.simulation_id)
