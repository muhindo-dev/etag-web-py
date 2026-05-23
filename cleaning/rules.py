"""Deterministic cleaning rules engine for animals, events, and farms."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date
from typing import Any

import numpy as np
import pandas as pd


# ============================================================================
# Cleaning Report
# ============================================================================

@dataclass
class CleaningReport:
    """Summary of what a cleaning pass changed."""
    table_name: str
    rows_input: int
    rows_output: int
    rows_dropped: int
    fields_imputed: dict[str, int]       # column -> count of values filled
    fields_coerced: dict[str, int]       # column -> count of type coercions
    rules_applied: list[str]
    warnings: list[str] = field(default_factory=list)

    @property
    def drop_rate(self) -> float:
        return round(100.0 * self.rows_dropped / self.rows_input, 2) if self.rows_input else 0.0


# ============================================================================
# Generic Helpers
# ============================================================================

def _count_changed(before: pd.Series, after: pd.Series) -> int:
    """Count values that changed between two series (NaN→value counts as change)."""
    return int((before.isna() & after.notna()).sum() | (before != after).sum())


def _coerce_numeric(df: pd.DataFrame, cols: list[str], fill: float | None = None) -> tuple[pd.DataFrame, dict[str, int]]:
    """Coerce columns to numeric, optionally fill NaN with fill value."""
    changed: dict[str, int] = {}
    for col in cols:
        if col not in df.columns:
            continue
        before = df[col].copy()
        df[col] = pd.to_numeric(df[col], errors="coerce")
        if fill is not None:
            df[col] = df[col].fillna(fill)
        changed[col] = _count_changed(before, df[col])
    return df, changed


def _coerce_datetime(df: pd.DataFrame, cols: list[str]) -> tuple[pd.DataFrame, dict[str, int]]:
    """Coerce columns to datetime, leaving unparseable as NaT."""
    changed: dict[str, int] = {}
    for col in cols:
        if col not in df.columns:
            continue
        before = df[col].copy()
        df[col] = pd.to_datetime(df[col], errors="coerce", utc=False)
        changed[col] = int(before.isna().sum() != df[col].isna().sum())
    return df, changed


# ============================================================================
# Table-Specific Cleaners
# ============================================================================

def clean_animals(df: pd.DataFrame) -> tuple[pd.DataFrame, CleaningReport]:
    """
    Apply deterministic cleaning rules to animals DataFrame.

    Rules applied:
    1. Drop rows missing both farm_id and administrator_id (orphaned records)
    2. Coerce weight to numeric; weight == 0 → NaN (sentinel for "not weighed");
       cap at (0, 2000] kg
    3. Coerce dob to datetime; null future dates; add dob_is_year_only flag
       (Jan-1 DOBs are often year-only precision, not a real birthday)
    4. Forward/backward-fill 'type' (species) within same farm group where missing
    5. Drop exact duplicates on (farm_id, v_id, e_id)
    """
    rules: list[str] = []
    warnings: list[str] = []
    rows_in = len(df)
    imputed: dict[str, int] = {}
    coerced: dict[str, int] = {}

    # Rule 1: drop orphaned records
    if "farm_id" in df.columns and "administrator_id" in df.columns:
        mask = df["farm_id"].isna() & df["administrator_id"].isna()
        dropped = int(mask.sum())
        if dropped:
            df = df[~mask].copy()
            warnings.append(f"Dropped {dropped} rows missing both farm_id and administrator_id")
        rules.append("Drop rows where farm_id AND administrator_id are both null")

    # Rule 2: numeric weight — 0 means "not weighed" (sentinel value in DB)
    if "weight" in df.columns:
        df, c = _coerce_numeric(df, ["weight"])
        coerced.update(c)
        # Treat weight == 0 as missing (not a real measurement)
        zero_weight = int((df["weight"] == 0).sum())
        if zero_weight:
            df.loc[df["weight"] == 0, "weight"] = np.nan
            warnings.append(f"Converted {zero_weight} zero weight values to NaN (sentinel for not-weighed)")
        # Also null truly out-of-range values
        invalid_weight = ((df["weight"] < 0) | (df["weight"] > 2000)).sum()
        if invalid_weight:
            df.loc[(df["weight"] < 0) | (df["weight"] > 2000), "weight"] = np.nan
            warnings.append(f"Nulled {int(invalid_weight)} out-of-range weight values (outside 0–2000 kg)")
        rules.append("Coerce weight to numeric; treat 0 as NaN; null values outside (0, 2000] kg")

    # Rule 3: dob — coerce, null future dates, add precision flag
    if "dob" in df.columns:
        df, c = _coerce_datetime(df, ["dob"])
        coerced.update(c)
        today = pd.Timestamp(date.today())

        future_dobs = int((df["dob"] > today).sum())
        if future_dobs:
            df.loc[df["dob"] > today, "dob"] = pd.NaT
            warnings.append(f"Nulled {future_dobs} future-dated dob values")

        # Year-only precision: DOB recorded as YYYY-01-01 (January 1st) is almost
        # certainly a year approximation, not a real birthday. Flag it so downstream
        # models can treat age as approximate for these animals.
        df["dob_is_year_only"] = (
            df["dob"].notna()
            & (df["dob"].dt.month == 1)
            & (df["dob"].dt.day == 1)
        ).astype(int)
        year_only_count = int(df["dob_is_year_only"].sum())
        if year_only_count:
            warnings.append(
                f"Flagged {year_only_count} animals with year-only DOB precision "
                f"(dob_is_year_only=1; DOB is YYYY-01-01)"
            )

        rules.append(
            "Coerce dob to datetime; null future dates; add dob_is_year_only flag "
            "(1 = only birth year known, DOB stored as YYYY-01-01)"
        )

    # Rule 4: forward/backward-fill 'type' (species) within farm group
    # Column is 'type' in the animals table, not 'species'
    type_col = "type" if "type" in df.columns else ("species" if "species" in df.columns else None)
    if type_col and "farm_id" in df.columns:
        before_null = int(df[type_col].isna().sum())
        sort_col = "id" if "id" in df.columns else df.columns[0]
        df[type_col] = (
            df.sort_values(sort_col)
              .groupby("farm_id", group_keys=False)[type_col]
              .transform(lambda s: s.ffill().bfill())
        )
        after_null = int(df[type_col].isna().sum())
        filled = before_null - after_null
        if filled > 0:
            imputed[type_col] = filled
        rules.append(f"Forward/backward fill '{type_col}' (species) within farm group")

    # Rule 5: drop exact duplicates on key fields
    key_cols = [c for c in ["farm_id", "v_id", "e_id"] if c in df.columns]
    if key_cols:
        before = len(df)
        df = df.drop_duplicates(subset=key_cols, keep="first")
        dropped_dups = before - len(df)
        if dropped_dups:
            warnings.append(f"Dropped {dropped_dups} duplicate rows on {key_cols}")
        rules.append(f"Drop exact duplicates on {key_cols}")

    report = CleaningReport(
        table_name="animals",
        rows_input=rows_in,
        rows_output=len(df),
        rows_dropped=rows_in - len(df),
        fields_imputed=imputed,
        fields_coerced=coerced,
        rules_applied=rules,
        warnings=warnings,
    )
    return df.reset_index(drop=True), report


def clean_events(df: pd.DataFrame) -> tuple[pd.DataFrame, CleaningReport]:
    """
    Apply deterministic cleaning rules to events DataFrame.

    Rules applied:
    1. Coerce milk/weight to numeric; cap negative values at 0
    2. Coerce temperature to numeric; null values outside [30, 45] °C
    3. Null milk values on non-milking events (data-entry contamination)
    4. Coerce created_at to datetime; drop rows where created_at is null
    5. Cap extreme milk values: null if > 500 L per session (impossible)
    6. Drop exact duplicates on (farm_id, animal_id, type, created_at)
    """
    rules: list[str] = []
    warnings: list[str] = []
    rows_in = len(df)
    imputed: dict[str, int] = {}
    coerced: dict[str, int] = {}

    # Rule 1: numeric milk/weight, cap negatives
    for col in ["milk", "weight"]:
        if col in df.columns:
            df, c = _coerce_numeric(df, [col])
            coerced.update(c)
            neg = int((df[col] < 0).sum())
            if neg:
                df.loc[df[col] < 0, col] = 0
                warnings.append(f"Clamped {neg} negative {col} values to 0")
    rules.append("Coerce milk/weight to numeric; clamp negatives to 0")

    # Rule 2: temperature sanity check [30, 45] °C
    if "temperature" in df.columns:
        df, c = _coerce_numeric(df, ["temperature"])
        coerced.update(c)
        invalid_temp = ((df["temperature"] < 30) | (df["temperature"] > 45)).sum()
        if invalid_temp:
            df.loc[(df["temperature"] < 30) | (df["temperature"] > 45), "temperature"] = np.nan
            warnings.append(f"Nulled {invalid_temp} implausible temperature values (outside 30–45°C)")
        rules.append("Null temperature values outside [30, 45] °C")

    # Rule 3: null milk on non-milking events
    if "milk" in df.columns and "type" in df.columns:
        non_milking_with_milk = (
            (df["type"].str.lower() != "milking") &
            df["milk"].notna() & (df["milk"] > 0)
        ).sum()
        if non_milking_with_milk:
            df.loc[(df["type"].str.lower() != "milking") & df["milk"].notna(), "milk"] = np.nan
            warnings.append(f"Nulled milk on {non_milking_with_milk} non-milking events")
        rules.append("Null milk values on non-milking event types")

    # Rule 4: drop events with no timestamp
    if "created_at" in df.columns:
        df, c = _coerce_datetime(df, ["created_at"])
        coerced.update(c)
        null_ts = int(df["created_at"].isna().sum())
        if null_ts:
            df = df[df["created_at"].notna()].copy()
            warnings.append(f"Dropped {null_ts} events with null created_at")
        rules.append("Drop events with null created_at timestamp")

    # Rule 5: cap extreme milk (> 500 L/session is impossible)
    if "milk" in df.columns:
        extreme_milk = int((df["milk"] > 500).sum())
        if extreme_milk:
            df.loc[df["milk"] > 500, "milk"] = np.nan
            warnings.append(f"Nulled {extreme_milk} extreme milk readings (> 500 L/session)")
        rules.append("Null milk readings above 500 L/session")

    # Rule 6: dedup on event signature
    key_cols = [c for c in ["farm_id", "animal_id", "type", "created_at"] if c in df.columns]
    if key_cols:
        before = len(df)
        df = df.drop_duplicates(subset=key_cols, keep="first")
        dropped_dups = before - len(df)
        if dropped_dups:
            warnings.append(f"Dropped {dropped_dups} duplicate events on {key_cols}")
        rules.append(f"Drop duplicate events on {key_cols}")

    report = CleaningReport(
        table_name="events",
        rows_input=rows_in,
        rows_output=len(df),
        rows_dropped=rows_in - len(df),
        fields_imputed=imputed,
        fields_coerced=coerced,
        rules_applied=rules,
        warnings=warnings,
    )
    return df.reset_index(drop=True), report


def clean_farms(df: pd.DataFrame) -> tuple[pd.DataFrame, CleaningReport]:
    """
    Apply deterministic cleaning rules to farms DataFrame.

    Rules applied:
    1. Coerce count columns to int; fill null counts with 0
    2. Recompute total_animals as sum of species counts where animals_count is null
    3. Coerce latitude/longitude to float; null implausible coordinates
    4. Drop farms with no name
    """
    rules: list[str] = []
    warnings: list[str] = []
    rows_in = len(df)
    imputed: dict[str, int] = {}
    coerced: dict[str, int] = {}

    # Rule 1: coerce count columns
    count_cols = [c for c in ["animals_count", "cattle_count", "goats_count", "sheep_count", "pigs_count"] if c in df.columns]
    if count_cols:
        df, c = _coerce_numeric(df, count_cols, fill=0)
        coerced.update(c)
        rules.append("Coerce herd count columns to numeric; fill nulls with 0")

    # Rule 2: recompute total animals where null
    if "animals_count" in df.columns and count_cols:
        species_cols = [c for c in ["cattle_count", "goats_count", "sheep_count", "pigs_count"] if c in df.columns]
        null_total = df["animals_count"].isna() | (df["animals_count"] == 0)
        if null_total.any() and species_cols:
            df.loc[null_total, "animals_count"] = df.loc[null_total, species_cols].sum(axis=1)
            imputed["animals_count"] = int(null_total.sum())
        rules.append("Recompute animals_count from species counts where null/zero")

    # Rule 3: coordinate sanity
    for coord, bounds in [("latitude", (-90, 90)), ("longitude", (-180, 180))]:
        if coord in df.columns:
            df, c = _coerce_numeric(df, [coord])
            coerced.update(c)
            oob = (df[coord] < bounds[0]) | (df[coord] > bounds[1])
            if oob.sum():
                df.loc[oob, coord] = np.nan
                warnings.append(f"Nulled {oob.sum()} out-of-bounds {coord} values")
            rules.append(f"Null {coord} values outside [{bounds[0]}, {bounds[1]}]")

    # Rule 4: drop no-name farms
    name_col = next((c for c in ["farm_name", "name"] if c in df.columns), None)
    if name_col:
        no_name = df[name_col].isna() | (df[name_col].str.strip() == "")
        if no_name.sum():
            df = df[~no_name].copy()
            warnings.append(f"Dropped {no_name.sum()} farms with no name")
        rules.append("Drop farms with null or empty name")

    report = CleaningReport(
        table_name="farms",
        rows_input=rows_in,
        rows_output=len(df),
        rows_dropped=rows_in - len(df),
        fields_imputed=imputed,
        fields_coerced=coerced,
        rules_applied=rules,
        warnings=warnings,
    )
    return df.reset_index(drop=True), report


# ============================================================================
# Dispatcher
# ============================================================================

CLEANERS = {
    "animals": clean_animals,
    "events": clean_events,
    "farms": clean_farms,
}


def clean_table(table_name: str, df: pd.DataFrame) -> tuple[pd.DataFrame, CleaningReport]:
    """Dispatch cleaning to the correct table cleaner."""
    if table_name not in CLEANERS:
        raise ValueError(f"No cleaner defined for table '{table_name}'. Available: {list(CLEANERS)}")
    return CLEANERS[table_name](df)
