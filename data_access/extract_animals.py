"""Read-only extractor for animals table."""

from __future__ import annotations

import pandas as pd

from data_access.base import BaseExtractor


class AnimalExtractor(BaseExtractor):
    table_name = "animals"

    def fetch(self, limit: int | None = None) -> pd.DataFrame:
        query = """
        SELECT id, farm_id, administrator_id, type, breed, sex, dob, e_id, v_id,
               weight, current_worth, parent_id, sire_id, status, created_at, updated_at
        FROM animals
        ORDER BY id DESC
        """
        if limit:
            query += " LIMIT :limit"
            return self._run_query(query, {"limit": limit})
        return self._run_query(query)


if __name__ == "__main__":
    frame = AnimalExtractor().fetch(limit=5)
    print(frame.to_string(index=False))