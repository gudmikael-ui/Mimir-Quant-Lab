"""Private strategy registry and governance evaluations."""

from typing import Annotated

from fastapi import APIRouter, HTTPException, Path

from core.agents.request_budget import run_blocking
from core.data.quote_store import QuoteStore, market_data_root
from core.governance.schema import DIMENSIONS, PROFILES, Evaluation, Qualification, Registration, Transition
from core.governance.store import Registry
from core.optimization.store import BusyError

router = APIRouter(prefix="/governance", tags=["portfolio-governance"])


async def call(method, *args):
    try:
        return await run_blocking(getattr(Registry(QuoteStore(market_data_root())), method), *args)
    except BusyError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from None
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from None


@router.get("/profiles")
async def profiles():
    return {key: dict(zip(DIMENSIONS, value)) for key, value in PROFILES.items()}


@router.get("/strategies")
async def strategies():
    return await call("strategies")


@router.post("/register")
async def register(body: Registration):
    return await call("register", body)


@router.post("/transition")
async def transition(body: Transition):
    return await call("transition", body)


@router.post("/qualify")
async def qualify(body: Qualification):
    return await call("qualify", body)


@router.post("/evaluate")
async def evaluate(body: Evaluation):
    return await call("evaluate", body)


@router.get("/evaluations")
async def evaluations():
    return await call("evaluations")


@router.get("/evaluations/{evaluation_id}")
async def result(evaluation_id: Annotated[str, Path(pattern=r"^[a-f0-9]{64}$")]):
    return await call("get_evaluation", evaluation_id)
