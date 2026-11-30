"""Private read-only browser access to the operator-imported market data library."""

from typing import Annotated

from fastapi import APIRouter, HTTPException, Query

from core.agents.request_budget import run_blocking
from core.data.quote_import import QuoteDataError
from core.data.quote_query import query_bars
from core.data.quote_store import QuoteStore, market_data_root

router = APIRouter(prefix="/market-data", tags=["market-data"])


@router.get("/datasets")
async def list_datasets():
    data = QuoteStore(market_data_root())
    return await run_blocking(data.list_datasets)


@router.get("/datasets/{dataset_id}/bars")
async def bars(dataset_id: str, timeframe: Annotated[str, Query(max_length=8)] = "1m",
               session: Annotated[str, Query(max_length=10)] = "all",
               since: Annotated[str | None, Query(max_length=40)] = None,
               as_of: Annotated[str | None, Query(max_length=40)] = None,
               limit: Annotated[int, Query(ge=1, le=5_000)] = 2_000,
               snapshot: Annotated[str | None, Query(max_length=64)] = None):
    data = QuoteStore(market_data_root())
    try:
        return await run_blocking(query_bars, data, dataset_id, timeframe, session=session,
                                  since=since, as_of=as_of, limit=limit, snapshot=snapshot)
    except (QuoteDataError, ValueError) as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from None
