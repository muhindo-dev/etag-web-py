"""Read-only extractor for events table."""

from __future__ import annotations

import pandas as pd

from data_access.base import BaseExtractor


class EventExtractor(BaseExtractor):
    table_name = "events"

    def fetch(self, limit: int | None = None) -> pd.DataFrame:
        query = """
        SELECT id, farm_id, animal_id, type, status, milk, weight, temperature,
               disease_id, disease_text, medicine_id, vaccine_id, created_at, updated_at
        FROM events
        ORDER BY id DESC
        """
        if limit:
            query += " LIMIT :limit"
            return self._run_query(query, {"limit": limit})
        return self._run_query(query)


if __name__ == "__main__":
    frame = EventExtractor().fetch(limit=5)
    print(frame.to_string(index=False))