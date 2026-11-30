"""Compatibility endpoint for the retired server-side script runner."""

from fastapi import APIRouter, HTTPException

from services.api.models import RunBacktestRequest, RunBacktestResponse

router = APIRouter(tags=["backtest"])


@router.post("/run-backtest", response_model=RunBacktestResponse, responses={403: {"description": "Script execution disabled"}})
async def run_backtest(request: RunBacktestRequest) -> RunBacktestResponse:
    """Reject server-side execution of HTTP-supplied Python."""
    raise HTTPException(status_code=403, detail="Server-side Python script execution is disabled.")
