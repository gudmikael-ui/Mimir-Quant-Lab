"""
Thread-safe in-memory data store for datasets, scripts, and results.

Uses a threading.Lock to ensure safe concurrent access from multiple
request handlers.
"""

from __future__ import annotations

from contextvars import ContextVar
import threading

from fastapi import HTTPException
from typing import Any, Dict, List, Optional

import pandas as pd


artifact_owner: ContextVar[str] = ContextVar("artifact_owner", default="local")
MAX_RECORDS = 24


class DataStore:
    """
    Singleton-style in-memory store for the trading platform API.

    Stores:
    - datasets: Parsed OHLC DataFrames keyed by dataset_id (UUID string).
    - scripts: Generated pattern/strategy scripts keyed by script_id.
    - results: Backtest and simulation results keyed by result_id.
    """

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._datasets: Dict[tuple[str, str], Dict[str, Any]] = {}
        self._scripts: Dict[tuple[str, str], Dict[str, Any]] = {}
        self._results: Dict[tuple[str, str], Dict[str, Any]] = {}

    # ------------------------------------------------------------------
    # Datasets
    # ------------------------------------------------------------------

    def save_dataset(self, dataset_id: str, df: pd.DataFrame, metadata: Dict[str, Any]) -> None:
        """Store a parsed OHLC DataFrame with its metadata."""
        with self._lock:
            key = (artifact_owner.get(), dataset_id)
            if key not in self._datasets and len(self._datasets) >= MAX_RECORDS:
                raise HTTPException(status_code=429, detail="In-memory artifact capacity reached.")
            self._datasets[key] = {
                "df": df,
                "metadata": metadata,
            }

    def get_dataset(self, dataset_id: str) -> Optional[Dict[str, Any]]:
        """Retrieve a dataset entry by ID. Returns None if not found."""
        with self._lock:
            return self._datasets.get((artifact_owner.get(), dataset_id))

    def get_dataframe(self, dataset_id: str) -> Optional[pd.DataFrame]:
        """Retrieve just the DataFrame for a dataset. Returns None if not found."""
        with self._lock:
            entry = self._datasets.get((artifact_owner.get(), dataset_id))
            if entry is None:
                return None
            return entry["df"]

    def get_metadata(self, dataset_id: str) -> Optional[Dict[str, Any]]:
        """Retrieve metadata for a dataset. Returns None if not found."""
        with self._lock:
            entry = self._datasets.get((artifact_owner.get(), dataset_id))
            if entry is None:
                return None
            return entry.get("metadata")

    def list_datasets(self) -> List[str]:
        """Return all stored dataset IDs."""
        with self._lock:
            return [dataset_id for owner, dataset_id in self._datasets if owner == artifact_owner.get()]

    def delete_dataset(self, dataset_id: str) -> bool:
        """Delete a dataset. Returns True if it existed."""
        with self._lock:
            return self._datasets.pop((artifact_owner.get(), dataset_id), None) is not None

    # ------------------------------------------------------------------
    # Scripts
    # ------------------------------------------------------------------

    def save_script(self, script_id: str, data: Dict[str, Any]) -> None:
        """Store a generated script."""
        with self._lock:
            key = (artifact_owner.get(), script_id)
            if key not in self._scripts and len(self._scripts) >= MAX_RECORDS:
                raise HTTPException(status_code=429, detail="In-memory artifact capacity reached.")
            self._scripts[key] = data

    def get_script(self, script_id: str) -> Optional[Dict[str, Any]]:
        """Retrieve a script by ID."""
        with self._lock:
            return self._scripts.get((artifact_owner.get(), script_id))

    # ------------------------------------------------------------------
    # Results
    # ------------------------------------------------------------------

    def save_result(self, result_id: str, data: Dict[str, Any]) -> None:
        """Store a backtest or simulation result."""
        with self._lock:
            key = (artifact_owner.get(), result_id)
            if key not in self._results and len(self._results) >= MAX_RECORDS:
                raise HTTPException(status_code=429, detail="In-memory artifact capacity reached.")
            self._results[key] = data

    def get_result(self, result_id: str) -> Optional[Dict[str, Any]]:
        """Retrieve a result by ID."""
        with self._lock:
            return self._results.get((artifact_owner.get(), result_id))


# Module-level singleton instance.
store = DataStore()
