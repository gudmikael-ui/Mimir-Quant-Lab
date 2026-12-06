"""Authenticated research execution. Accepts declarative actions only."""

from fastapi import APIRouter, HTTPException

from core.agents.request_budget import run_blocking
from core.data.quote_store import QuoteStore, market_data_root
from core.execution.engine import run_execution, wire
from core.execution.models import ENGINE_VERSION, ExecutionRequest, PROFILES

router = APIRouter(prefix="/execution", tags=["canonical-execution"])


@router.get("/profiles")
async def profiles():
    return {"engine_version": ENGINE_VERSION,
            "profiles": wire({name: value.model_dump() for name, value in PROFILES.items()})}


@router.post("/run")
async def run(request: ExecutionRequest):
    try:
        return await run_blocking(run_execution, QuoteStore(market_data_root()), request)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from None
