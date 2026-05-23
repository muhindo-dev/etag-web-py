"""Read-only extractor for drug consumption data from treatment events.

Drug usage in U-LITS is recorded in two places:
  1. events table — Treatment / Batch Treatment rows, via medicine_name /
     medicine_text / medicine_quantity fields  ← PRIMARY (full history)
  2. drug_restock_requests + drug_restock_items ← SECONDARY (from May 2026)

NOTE: drug_stock_batches does NOT exist in production; its migration has a
'return;' before the Schema::create call.  Do not query that table.

All queries are enrollment-gated: only farms with
  farm_monitoring_profiles.is_active = TRUE
are included.  This matches the training gate in all ML models.
"""

from __future__ import annotations

import logging
import re
from datetime import date, timedelta

import pandas as pd
from sqlalchemy import text

from config.db import get_session

logger = logging.getLogger(__name__)

# ============================================================================
# Drug name normalisation
# ============================================================================

# Maps regex patterns → canonical drug name.
# Built from Farm 186 real drug history + common Uganda veterinary drug names.
# Add more entries as new drugs appear in the system.
_DRUG_ALIASES: list[tuple[str, str]] = [
    # Oxytetracyclines (many trade names, all the same active)
    (r"oxy[\s\-]?tet|oxytet|oxy\s*genla|oxy\s*hcl|oxy\s*\d+|oxytetracycline|otc", "oxytetracycline"),
    # Tetranor family
    (r"tetranor", "tetranor"),
    # Bupanor (ECF treatment)
    (r"bupanor", "bupanor_ecf"),
    # Norotraz (acaricide / tick control)
    (r"norotraz", "norotraz_acaricide"),
    # Milbitraz (acaricide)
    (r"milbitraz", "milbitraz_acaricide"),
    # Ivermectin (broad antiparasitic)
    (r"ivermectin|ivomec|ivermax", "ivermectin"),
    # Levafas Diamond (dewormer)
    (r"levafas", "levafas_diamond_dewormer"),
    # DEXAPOWER (dexamethasone / anti-inflammatory steroid)
    (r"dexapower|dexa\s*power|dexamethasone", "dexamethasone_steroid"),
    # Penicillin + Streptomycin combinations
    (r"pent\s*strep|pen\s*strep|pen\s*and\s*strep|penicillin.*strep|benzyl.*pen", "penicillin_streptomycin"),
    # Butachem (antibiotic)
    (r"butachem", "butachem"),
    # Albendazole / Valbazen (dewormer)
    (r"albendazole|valbazen|alben", "albendazole_dewormer"),
    # FMD vaccine
    (r"fmd\s*vacc|foot.*mouth.*vacc|aftovax", "fmd_vaccine"),
    # ECF vaccine (Muguga cocktail)
    (r"ecf\s*vacc|muguga|theileria\s*vacc", "ecf_vaccine"),
    # Enrofloxacin (antibiotic)
    (r"enroflox|baytril|enro", "enrofloxacin"),
    # Sulphamethazine / Sulpha drugs
    (r"sulpha|sulfa|sulphameth", "sulphamethazine"),
    # Vitamins / Mineral supplements
    (r"vitamin\s*[adbce]|multivit|mineral\s*sup|vit\s*[adbce]", "vitamin_supplement"),
    # Trypanocides (Trypanosomosis treatment)
    (r"diminazen|berenil|samorin|isometamidium|tryp", "trypanocide"),
    # Anthelmintics (general dewormer if no specific name)
    (r"anthelm|worm.*er|fenbend|mebend", "anthelmintic_dewormer"),
]

# Compile patterns once
_COMPILED_ALIASES = [(re.compile(pat, re.IGNORECASE), canon) for pat, canon in _DRUG_ALIASES]


def normalise_drug_name(raw: str | None) -> str:
    """Map a raw drug name/text to a canonical name for grouping.

    Returns the canonical name if a pattern matches, otherwise returns a
    cleaned lowercase version of the raw text (preserves unknown drugs).
    """
    if not raw or str(raw).strip() in ("", "nan", "None", "none"):
        return "unknown"
    cleaned = str(raw).strip()
    for pattern, canonical in _COMPILED_ALIASES:
        if pattern.search(cleaned):
            return canonical
    # No match — lowercase and strip but keep as-is for future pattern additions
    return cleaned.lower()


# ============================================================================
# Source A: Treatment events
# ============================================================================

class DrugEventExtractor:
    """Extract drug consumption records from treatment events."""

    _vet_drug_cache: dict[str, str] | None = None

    def _load_vet_drug_map(self) -> dict[str, str]:
        """Return {str(id): name} from the vet_drugs table (cached in class variable)."""
        if DrugEventExtractor._vet_drug_cache is not None:
            return DrugEventExtractor._vet_drug_cache
        try:
            with get_session() as session:
                rows = session.execute(text("SELECT id, name FROM vet_drugs")).fetchall()
            DrugEventExtractor._vet_drug_cache = {str(r[0]): r[1] for r in rows if r[1]}
        except Exception:
            DrugEventExtractor._vet_drug_cache = {}
        return DrugEventExtractor._vet_drug_cache

    @staticmethod
    def _resolve_drug_raw(drug_raw: str, medicine_id_raw: str | None, vet_map: dict[str, str]) -> str:
        """Resolve numeric-only drug_raw to a real name where possible.

        When the Flutter app stores a catalog ID instead of a drug name, drug_raw
        is a bare integer string (e.g. '171'). We attempt resolution in order:
          1. vet_drugs lookup (IDs 1–19)
          2. unknown_drug_{N}  — trackable slug for unresolved IDs
          3. 'unknown'         — both fields truly empty
        """
        raw = str(drug_raw).strip() if drug_raw else "unknown"
        if raw == "unknown" or raw == "":
            # Try medicine_id_raw as a final fallback
            if medicine_id_raw and str(medicine_id_raw).strip() not in ("", "0", "None"):
                mid = str(medicine_id_raw).strip()
                return vet_map.get(mid, f"unknown_drug_{mid}")
            return "unknown"

        # If drug_raw is purely numeric, it's a catalog ID
        if raw.isdigit():
            return vet_map.get(raw, f"unknown_drug_{raw}")

        return raw

    def fetch_all(
        self,
        days_back: int | None = None,
        farm_id: int | None = None,
    ) -> pd.DataFrame:
        """
        Fetch drug consumption from Treatment / Batch Treatment events.

        Parameters
        ----------
        days_back : int | None
            If set, restrict to events within last N days.
        farm_id : int | None
            If set, restrict to one farm.

        Returns
        -------
        pd.DataFrame with columns:
            event_id, farm_id, animal_id, event_date (DATE), event_type,
            drug_raw, drug_canonical, qty_raw, qty_numeric, treatment_count,
            medicine_expiry_date, disease_text
        """
        where_parts = [
            "e.type IN ('Treatment', 'Batch Treatment')",
            "fmp.is_active = TRUE",
        ]
        params: dict = {}

        if days_back is not None:
            since = (date.today() - timedelta(days=days_back)).isoformat()
            where_parts.append("e.created_at >= :since")
            params["since"] = since

        if farm_id is not None:
            where_parts.append("e.farm_id = :farm_id")
            params["farm_id"] = farm_id

        where_clause = " AND ".join(where_parts)

        sql = text(f"""
            SELECT
                e.id                        AS event_id,
                e.farm_id,
                e.animal_id,
                DATE(e.created_at)          AS event_date,
                e.type                      AS event_type,
                COALESCE(
                    NULLIF(TRIM(e.medicine_name), ''),
                    NULLIF(TRIM(e.medicine_text), ''),
                    'unknown'
                )                           AS drug_raw,
                NULLIF(TRIM(e.medicine_id), '')  AS medicine_id_raw,
                e.medicine_quantity         AS qty_raw,
                e.medicine_expiry_date,
                e.disease_text,
                e.symptoms
            FROM events e
            INNER JOIN farm_monitoring_profiles fmp
                   ON fmp.farm_id = e.farm_id
            WHERE {where_clause}
            ORDER BY e.farm_id, e.created_at
        """)

        with get_session() as session:
            df = pd.DataFrame(session.execute(sql, params).mappings().all())

        if df.empty:
            logger.info("No drug treatment events found (farm_id=%s, days_back=%s)", farm_id, days_back)
            return df

        # Resolve medicine_id against vet_drugs lookup, then normalise drug name.
        # When medicine_name/medicine_text is a bare integer, it's a Flutter-side
        # catalog ID stored as text — resolve those we can (vet_drugs IDs 1-19),
        # label the rest unknown_drug_{N} so they remain trackable.
        vet_drug_map = self._load_vet_drug_map()
        df["drug_raw"] = df.apply(
            lambda r: self._resolve_drug_raw(r["drug_raw"], r.get("medicine_id_raw"), vet_drug_map),
            axis=1,
        )

        # Normalise drug name
        df["drug_canonical"] = df["drug_raw"].apply(normalise_drug_name)

        # Parse quantity — stored as free text ("2 vials", "500ml", "3", etc.)
        df["qty_numeric"] = (
            df["qty_raw"]
              .astype(str)
              .str.extract(r"(\d+(?:\.\d+)?)", expand=False)
              .astype(float, errors="ignore")
        )
        df["qty_numeric"] = pd.to_numeric(df["qty_numeric"], errors="coerce").fillna(1.0)

        # Parse event_date
        df["event_date"] = pd.to_datetime(df["event_date"], errors="coerce")

        logger.info(
            "DrugEventExtractor: %d treatment events, %d unique canonical drugs, farm_id=%s",
            len(df), df["drug_canonical"].nunique(), farm_id
        )
        return df

    def monthly_consumption(
        self,
        days_back: int | None = None,
        farm_id: int | None = None,
    ) -> pd.DataFrame:
        """
        Aggregate drug consumption to monthly farm × drug totals.

        Returns
        -------
        pd.DataFrame with columns:
            farm_id, drug_canonical, year_month (YYYY-MM str), treatment_count,
            animals_treated, total_qty, avg_qty
        """
        raw = self.fetch_all(days_back=days_back, farm_id=farm_id)
        if raw.empty:
            return raw

        raw["year_month"] = raw["event_date"].dt.to_period("M").astype(str)

        monthly = (
            raw.groupby(["farm_id", "drug_canonical", "year_month"], as_index=False)
               .agg(
                   treatment_count=("event_id", "count"),
                   animals_treated=("animal_id", "nunique"),
                   total_qty=("qty_numeric", "sum"),
                   avg_qty=("qty_numeric", "mean"),
               )
               .sort_values(["farm_id", "drug_canonical", "year_month"])
        )
        return monthly

    def top_drugs_for_farm(self, farm_id: int, top_n: int = 10) -> pd.DataFrame:
        """Return the top N drugs by total treatment count for a farm."""
        raw = self.fetch_all(farm_id=farm_id)
        if raw.empty:
            return raw
        summary = (
            raw.groupby("drug_canonical", as_index=False)
               .agg(
                   total_treatments=("event_id", "count"),
                   total_qty=("qty_numeric", "sum"),
                   first_use=("event_date", "min"),
                   last_use=("event_date", "max"),
               )
               .sort_values("total_treatments", ascending=False)
               .head(top_n)
        )
        return summary


# ============================================================================
# Source B: Formal restock requests (from May 2026)
# ============================================================================

class DrugRestockExtractor:
    """Extract drug restock request records.

    These are the formal drug request forms submitted via the Flutter app.
    Only available from May 2026 (when the table was created).
    """

    def fetch_all(self, farm_id: int | None = None) -> pd.DataFrame:
        """
        Fetch all approved/submitted restock request items.

        Returns
        -------
        pd.DataFrame with columns:
            request_id, ref_number, drug_name, drug_canonical, unit_type,
            qty, unit_price, total, submitted_at, status
        """
        where_parts = ["drr.status IN ('submitted', 'approved')"]
        params: dict = {}

        # Note: drug_restock_requests links to administrators (users), not farms directly.
        # Filter by farm via administrator → we skip the farm filter here since
        # the table has no farm_id column.  Downstream joins handle farm mapping.
        sql = text(f"""
            SELECT
                drr.id              AS request_id,
                drr.administrator_id,
                drr.ref_number,
                drr.submitted_at,
                drr.status,
                dri.id              AS item_id,
                dri.drug_name,
                dri.unit_type,
                dri.qty,
                dri.unit_price,
                dri.total,
                dri.note
            FROM drug_restock_items dri
            INNER JOIN drug_restock_requests drr ON drr.id = dri.request_id
            WHERE {' AND '.join(where_parts)}
            ORDER BY drr.submitted_at DESC
        """)

        try:
            with get_session() as session:
                df = pd.DataFrame(session.execute(sql, params).mappings().all())
        except Exception as exc:
            # Table may not exist on older DB versions — degrade gracefully
            logger.warning("DrugRestockExtractor: could not query restock tables: %s", exc)
            return pd.DataFrame()

        if df.empty:
            return df

        df["drug_canonical"] = df["drug_name"].apply(normalise_drug_name)
        df["submitted_at"] = pd.to_datetime(df["submitted_at"], errors="coerce")
        df["qty"] = pd.to_numeric(df["qty"], errors="coerce").fillna(0)
        return df


# ============================================================================
# CLI smoke test
# ============================================================================

if __name__ == "__main__":
    import sys
    logging.basicConfig(level=logging.INFO, stream=sys.stdout,
                        format="%(levelname)s %(name)s: %(message)s")

    farm = int(sys.argv[1]) if len(sys.argv) > 1 else 186
    print(f"\n=== Drug Event Extractor — Farm {farm} ===")

    ext = DrugEventExtractor()
    top = ext.top_drugs_for_farm(farm)
    if top.empty:
        print("No drug treatment events found.")
    else:
        print(f"\nTop drugs by treatment count:\n{top.to_string(index=False)}")

    monthly = ext.monthly_consumption(farm_id=farm, days_back=730)
    if not monthly.empty:
        print(f"\nMonthly consumption sample ({len(monthly)} rows):")
        print(monthly.tail(10).to_string(index=False))

    print("\n=== Restock Requests ===")
    restock = DrugRestockExtractor().fetch_all()
    if restock.empty:
        print("No restock request data available.")
    else:
        print(f"{len(restock)} restock items found.")
        print(restock.head(5).to_string(index=False))
