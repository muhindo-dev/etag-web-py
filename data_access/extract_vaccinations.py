"""Read-only extractor for farm_vaccination_records table."""

from __future__ import annotations

import pandas as pd

from data_access.base import BaseExtractor


class VaccinationExtractor(BaseExtractor):
    table_name = "farm_vaccination_records"

    def fetch(self, limit: int | None = None) -> pd.DataFrame:
        query = """
        SELECT id, farm_id, district_id, vaccine_main_stock_id,
               district_vaccine_stock_id, created_by_id,
               number_of_doses, number_of_animals_vaccinated,
               vaccination_batch_number, created_at, updated_at
        FROM farm_vaccination_records
        ORDER BY id DESC
        """
        if limit:
            query += " LIMIT :limit"
            return self._run_query(query, {"limit": limit})
        return self._run_query(query)


if __name__ == "__main__":
    df = VaccinationExtractor().fetch(limit=5)
    print(f"Vaccination records: {len(df)} rows")
    print(df.to_string(index=False))
