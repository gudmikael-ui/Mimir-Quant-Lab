"""Private checkpointed optimization endpoints."""

from typing import Annotated

from fastapi import APIRouter, HTTPException, Path
from pydantic import Field

from core.agents.request_budget import run_blocking
from core.data.quote_store import QuoteStore, market_data_root
from core.execution.models import StrictModel
from core.optimization.schema import Experiment
from core.optimization.store import BusyError, Optimizer

router = APIRouter(prefix="/optimization", tags=["canonical-optimization"])
ExperimentId = Annotated[str, Field(pattern=r"^[a-f0-9]{64}$")]


class ExperimentKey(StrictModel):
    experiment_id: ExperimentId


async def call(method, *args):
    try:
        optimizer = Optimizer(QuoteStore(market_data_root()))
        return await run_blocking(getattr(optimizer, method), *args)
    except BusyError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from None
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from None


@router.get("/history")
async def history():
    return await call("list")


@router.get("/{experiment_id}")
async def get(experiment_id: Annotated[str, Path(pattern=r"^[a-f0-9]{64}$")]):
    return await call("get", experiment_id)


@router.post("/start")
async def start(spec: Experiment):
    return await call("start", spec)


@router.post("/step")
async def step(body: ExperimentKey):
    return await call("step", body.experiment_id)


@router.post("/pause")
async def pause(body: ExperimentKey):
    return await call("pause", body.experiment_id)


@router.post("/holdout")
async def holdout(body: ExperimentKey):
    return await call("reveal", body.experiment_id)
