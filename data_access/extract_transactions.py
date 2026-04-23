"""Read-only extractor for transactions table."""

from __future__ import annotations

import pandas as pd

from data_access.base import BaseExtractor


class TransactionExtractor(BaseExtractor):
    table_name = "transactions"

    def fetch(self, limit: int | None = None) -> pd.DataFrame:
        query = """
        SELECT id, farm_id, district_id, sub_county_id, administrator_id,
               finance_category_id, amount, is_income, description,
               transaction_date, created_at, updated_at
        FROM transactions
        ORDER BY transaction_date DESC
        """
        if limit:
            query += " LIMIT :limit"
            return self._run_query(query, {"limit": limit})
        return self._run_query(query)

    def fetch_by_farm(self, farm_id: int) -> pd.DataFrame:
        query = """
        SELECT id, farm_id, finance_category_id, amount, is_income,
               description, transaction_date, created_at
        FROM transactions
        WHERE farm_id = :farm_id
        ORDER BY transaction_date DESC
        """
        return self._run_query(query, {"farm_id": farm_id})


if __name__ == "__main__":
    df = TransactionExtractor().fetch(limit=5)
    print(f"Transactions: {len(df)} rows")
    print(df.to_string(index=False))
