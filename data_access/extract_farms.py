"""Read-only extractor for farms table."""

from __future__ import annotations

import pandas as pd

from data_access.base import BaseExtractor


class FarmExtractor(BaseExtractor):
    table_name = "farms"

    def fetch(self, limit: int | None = None) -> pd.DataFrame:
        query = """
        SELECT id, administrator_id, district_id, sub_county_id,
               holding_code, name AS farm_name, latitude, longitude,
               farm_type, size, animals_count, cattle_count, goats_count,
               sheep_count, pigs_count, created_at, updated_at
        FROM farms
        ORDER BY id DESC
        """
        if limit:
            query += " LIMIT :limit"
            return self._run_query(query, {"limit": limit})
        return self._run_query(query)


if __name__ == "__main__":
    frame = FarmExtractor().fetch(limit=5)
    print(frame.to_string(index=False))