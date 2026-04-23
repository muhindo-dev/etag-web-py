"""Read-only extractor for pregnant_animals table."""

from __future__ import annotations

import pandas as pd

from data_access.base import BaseExtractor


class PregnancyExtractor(BaseExtractor):
    table_name = "pregnant_animals"

    def fetch(self, limit: int | None = None) -> pd.DataFrame:
        query = """
        SELECT id, animal_id, administrator_id, district_id, sub_county_id,
               original_status, current_status, fertilization_method,
               expected_sex, details, created_at, updated_at
        FROM pregnant_animals
        ORDER BY id DESC
        """
        if limit:
            query += " LIMIT :limit"
            return self._run_query(query, {"limit": limit})
        return self._run_query(query)


if __name__ == "__main__":
    df = PregnancyExtractor().fetch(limit=5)
    print(f"Pregnant animals: {len(df)} rows")
    print(df.to_string(index=False))
