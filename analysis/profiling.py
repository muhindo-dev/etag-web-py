"""Reusable table profiling utilities for core analytics datasets."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
import json

from sqlalchemy import text
from sqlalchemy.engine import Result

from config.db import get_session
from config.settings import get_settings

DEFAULT_CORE_TABLES = ["animals", "events", "farms"]
FRESHNESS_CANDIDATES = ["updated_at", "created_at"]
UNIQUENESS_CANDIDATES = ["id", "e_id", "v_id", "holding_code", "registered_id"]


@dataclass(frozen=True)
class TableProfile:
    table_name: str
    row_count: int
    null_rates: dict[str, dict[str, float | int]]
    duplicate_checks: dict[str, int]
    uniqueness: dict[str, dict[str, int | float]]
    freshness_window: dict[str, str | int | None]

    def as_dict(self) -> dict:
        return {
            "table_name": self.table_name,
            "row_count": self.row_count,
            "null_rates": self.null_rates,
            "duplicate_checks": self.duplicate_checks,
            "uniqueness": self.uniqueness,
            "freshness_window": self.freshness_window,
        }


def _quote_identifier(identifier: str) -> str:
    if not identifier.replace("_", "").isalnum():
        raise ValueError(f"Unsafe identifier: {identifier}")
    return f"`{identifier}`"


def _fetch_columns(table_name: str) -> list[str]:
    with get_session() as session:
        result: Result = session.execute(text(f"SHOW COLUMNS FROM {_quote_identifier(table_name)}"))
        rows = result.fetchall()
    return [row[0] for row in rows]


def _row_count(table_name: str) -> int:
    query = text(f"SELECT COUNT(*) FROM {_quote_identifier(table_name)}")
    with get_session() as session:
        return int(session.execute(query).scalar_one())


def _null_rates(table_name: str, columns: list[str], row_count: int) -> dict[str, dict[str, float | int]]:
    if not columns:
        return {}

    expressions = [
        f"SUM(CASE WHEN {_quote_identifier(column)} IS NULL THEN 1 ELSE 0 END) AS {_quote_identifier(column + '__nulls')}"
        for column in columns
    ]
    query = text(f"SELECT {', '.join(expressions)} FROM {_quote_identifier(table_name)}")

    with get_session() as session:
        row = session.execute(query).mappings().one()

    rates: dict[str, dict[str, float | int]] = {}
    for column in columns:
        null_count = int(row[f"{column}__nulls"] or 0)
        null_rate = round((null_count / row_count), 6) if row_count > 0 else 0.0
        rates[column] = {"null_count": null_count, "null_rate": null_rate}
    return rates


def _duplicate_checks(table_name: str, columns: list[str], row_count: int) -> dict[str, int]:
    if "id" not in columns:
        return {"duplicate_rows_by_id": 0}

    query = text(
        f"SELECT COUNT(DISTINCT {_quote_identifier('id')}) FROM {_quote_identifier(table_name)}"
    )
    with get_session() as session:
        distinct_count = int(session.execute(query).scalar_one() or 0)

    return {"duplicate_rows_by_id": max(row_count - distinct_count, 0)}


def _uniqueness(table_name: str, columns: list[str], row_count: int) -> dict[str, dict[str, int | float]]:
    usable_columns = [column for column in UNIQUENESS_CANDIDATES if column in columns]
    if not usable_columns:
        return {}

    parts = [
        f"COUNT(DISTINCT {_quote_identifier(column)}) AS {_quote_identifier(column + '__distincts')}"
        for column in usable_columns
    ]
    query = text(f"SELECT {', '.join(parts)} FROM {_quote_identifier(table_name)}")

    with get_session() as session:
        row = session.execute(query).mappings().one()

    metrics: dict[str, dict[str, int | float]] = {}
    for column in usable_columns:
        distinct_count = int(row[f"{column}__distincts"] or 0)
        ratio = round((distinct_count / row_count), 6) if row_count > 0 else 0.0
        metrics[column] = {
            "distinct_count": distinct_count,
            "duplicate_count": max(row_count - distinct_count, 0),
            "uniqueness_ratio": ratio,
        }
    return metrics


def _to_datetime(value: object) -> datetime | None:
    if value is None:
        return None
    if isinstance(value, datetime):
        return value
    if isinstance(value, str):
        normalized = value.replace("Z", "+00:00")
        try:
            parsed = datetime.fromisoformat(normalized)
            if parsed.tzinfo is not None:
                return parsed.astimezone(UTC).replace(tzinfo=None)
            return parsed
        except ValueError:
            return None
    return None


def _freshness_window(table_name: str, columns: list[str]) -> dict[str, str | int | None]:
    freshness_column = next((column for column in FRESHNESS_CANDIDATES if column in columns), None)
    if freshness_column is None:
        return {
            "column": None,
            "min_timestamp": None,
            "max_timestamp": None,
            "staleness_days": None,
        }

    query = text(
        f"SELECT MIN({_quote_identifier(freshness_column)}), "
        f"MAX({_quote_identifier(freshness_column)}) "
        f"FROM {_quote_identifier(table_name)}"
    )
    with get_session() as session:
        min_timestamp, max_timestamp = session.execute(query).one()

    max_ts_dt = _to_datetime(max_timestamp)
    staleness_days: int | None = None
    if max_ts_dt is not None:
        now = datetime.now(UTC).replace(tzinfo=None)
        staleness_days = max((now - max_ts_dt).days, 0)

    return {
        "column": freshness_column,
        "min_timestamp": str(min_timestamp) if min_timestamp is not None else None,
        "max_timestamp": str(max_timestamp) if max_timestamp is not None else None,
        "staleness_days": staleness_days,
    }


def profile_table(table_name: str) -> TableProfile:
    columns = _fetch_columns(table_name)
    row_count = _row_count(table_name)

    return TableProfile(
        table_name=table_name,
        row_count=row_count,
        null_rates=_null_rates(table_name, columns, row_count),
        duplicate_checks=_duplicate_checks(table_name, columns, row_count),
        uniqueness=_uniqueness(table_name, columns, row_count),
        freshness_window=_freshness_window(table_name, columns),
    )


def run_core_table_profiling(table_names: list[str] | None = None) -> dict:
    tables = table_names or DEFAULT_CORE_TABLES
    generated_at = datetime.now(UTC).isoformat()

    profiles = [profile_table(table_name).as_dict() for table_name in tables]
    return {
        "generated_at": generated_at,
        "tables": profiles,
    }


def write_profile_outputs(profile_data: dict, output_dir: Path | None = None) -> tuple[Path, Path]:
    settings = get_settings()
    target_dir = output_dir or settings.output_dir / "profiling"
    target_dir.mkdir(parents=True, exist_ok=True)

    run_id = datetime.now(UTC).strftime("%Y%m%dT%H%M%SZ")
    json_path = target_dir / f"core_table_profile_{run_id}.json"
    md_path = target_dir / f"core_table_profile_{run_id}.md"

    json_path.write_text(json.dumps(profile_data, indent=2), encoding="utf-8")

    md_lines = [
        "# Core Table Profiling Report",
        "",
        f"Generated at: {profile_data['generated_at']}",
        "",
    ]

    for table_profile in profile_data["tables"]:
        md_lines.append(f"## Table: {table_profile['table_name']}")
        md_lines.append(f"- Row count: {table_profile['row_count']}")
        duplicate_count = table_profile["duplicate_checks"].get("duplicate_rows_by_id", 0)
        md_lines.append(f"- Duplicate rows by id: {duplicate_count}")

        freshness = table_profile["freshness_window"]
        md_lines.append(
            "- Freshness window: "
            f"column={freshness['column']}, min={freshness['min_timestamp']}, "
            f"max={freshness['max_timestamp']}, staleness_days={freshness['staleness_days']}"
        )

        md_lines.append("- Null rates:")
        for column, metric in table_profile["null_rates"].items():
            md_lines.append(
                f"  - {column}: null_count={metric['null_count']}, null_rate={metric['null_rate']}"
            )

        md_lines.append("- Uniqueness:")
        for column, metric in table_profile["uniqueness"].items():
            md_lines.append(
                "  - "
                f"{column}: distinct_count={metric['distinct_count']}, "
                f"duplicate_count={metric['duplicate_count']}, "
                f"uniqueness_ratio={metric['uniqueness_ratio']}"
            )
        md_lines.append("")

    md_path.write_text("\n".join(md_lines), encoding="utf-8")
    return json_path, md_path
