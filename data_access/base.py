"""Base extractor contracts and shared extraction helpers."""

from __future__ import annotations

from abc import ABC, abstractmethod

import pandas as pd
from sqlalchemy import text

from config.db import get_session


class BaseExtractor(ABC):
    """Common contract for read-only table extractors."""

    table_name: str = ""

    @abstractmethod
    def fetch(self, limit: int | None = None) -> pd.DataFrame:
        """Return extracted records as a DataFrame."""

    def _run_query(self, query: str, params: dict | None = None) -> pd.DataFrame:
        with get_session() as session:
            result = session.execute(text(query), params or {})
            rows = result.mappings().all()
        return pd.DataFrame(rows)