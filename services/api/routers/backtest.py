"""Compatibility endpoint for the retired server-side script runner."""

from fastapi import APIRouter

from services.api.models import RunBacktestRequest, RunBacktestResponse

from services.api.security import reject_legacy_script

router = APIRouter(tags=["backtest"])


@router.post("/run-backtest", response_model=RunBacktestResponse, responses={403: {"description": "Script execution disabled"}})
async def run_backtest(request: RunBacktestRequest) -> RunBacktestResponse:
    """Reject server-side execution of HTTP-supplied Python."""
    reject_legacy_script("Server-side Python is disabled. Create or convert the strategy to JavaScript and use Run Backtest in the Code tab.")
