"""Migration: 0005_add_points_system_columns

Adds points-system columns for monitoring KPI scoring:
- point_weight on KPI settings
- per-KPI points on KPI results
- per-snapshot points totals for trend analysis
- run-level average points summary
"""

from __future__ import annotations

from sqlalchemy import Engine, inspect, text
from sqlalchemy.exc import SQLAlchemyError


MIGRATION_ID = "0005"
DESCRIPTION = "add_points_system_columns"


def _column_names(engine: Engine, table_name: str) -> set[str]:
    inspector = inspect(engine)
    return {col["name"] for col in inspector.get_columns(table_name)}


def up(engine: Engine) -> None:
    """Apply migration: add points columns if absent."""
    statements: list[str] = []

    settings_cols = _column_names(engine, "farm_monitoring_kpi_settings")
    if "point_weight" not in settings_cols:
        statements.append(
            "ALTER TABLE farm_monitoring_kpi_settings "
            "ADD COLUMN point_weight INT NOT NULL DEFAULT 5"
        )

    run_cols = _column_names(engine, "farm_monitoring_runs")
    if "average_points" not in run_cols:
        statements.append(
            "ALTER TABLE farm_monitoring_runs "
            "ADD COLUMN average_points FLOAT NULL"
        )

    snapshot_cols = _column_names(engine, "farm_monitoring_snapshots")
    if "total_data_quality_points" not in snapshot_cols:
        statements.append(
            "ALTER TABLE farm_monitoring_snapshots "
            "ADD COLUMN total_data_quality_points INT NOT NULL DEFAULT 0"
        )
    if "total_kpi_points" not in snapshot_cols:
        statements.append(
            "ALTER TABLE farm_monitoring_snapshots "
            "ADD COLUMN total_kpi_points INT NOT NULL DEFAULT 0"
        )
    if "total_combined_points" not in snapshot_cols:
        statements.append(
            "ALTER TABLE farm_monitoring_snapshots "
            "ADD COLUMN total_combined_points INT NOT NULL DEFAULT 0"
        )
    if "max_points_possible" not in snapshot_cols:
        statements.append(
            "ALTER TABLE farm_monitoring_snapshots "
            "ADD COLUMN max_points_possible INT NOT NULL DEFAULT 0"
        )
    if "points_percent" not in snapshot_cols:
        statements.append(
            "ALTER TABLE farm_monitoring_snapshots "
            "ADD COLUMN points_percent FLOAT NOT NULL DEFAULT 0"
        )

    kpi_cols = _column_names(engine, "farm_monitoring_kpi_results")
    if "data_quality_points" not in kpi_cols:
        statements.append(
            "ALTER TABLE farm_monitoring_kpi_results "
            "ADD COLUMN data_quality_points INT NULL"
        )
    if "kpi_points" not in kpi_cols:
        statements.append(
            "ALTER TABLE farm_monitoring_kpi_results "
            "ADD COLUMN kpi_points INT NULL"
        )
    if "point_weight" not in kpi_cols:
        statements.append(
            "ALTER TABLE farm_monitoring_kpi_results "
            "ADD COLUMN point_weight INT NOT NULL DEFAULT 5"
        )
    if "combined_points" not in kpi_cols:
        statements.append(
            "ALTER TABLE farm_monitoring_kpi_results "
            "ADD COLUMN combined_points INT NULL"
        )

    with engine.begin() as conn:
        for stmt in statements:
            conn.execute(text(stmt))


def down(engine: Engine) -> None:
    """Revert migration: drop points columns if present."""
    try:
        with engine.begin() as conn:
            settings_cols = _column_names(engine, "farm_monitoring_kpi_settings")
            if "point_weight" in settings_cols:
                conn.execute(text("ALTER TABLE farm_monitoring_kpi_settings DROP COLUMN point_weight"))

            run_cols = _column_names(engine, "farm_monitoring_runs")
            if "average_points" in run_cols:
                conn.execute(text("ALTER TABLE farm_monitoring_runs DROP COLUMN average_points"))

            snapshot_cols = _column_names(engine, "farm_monitoring_snapshots")
            for col in (
                "total_data_quality_points",
                "total_kpi_points",
                "total_combined_points",
                "max_points_possible",
                "points_percent",
            ):
                if col in snapshot_cols:
                    conn.execute(text(f"ALTER TABLE farm_monitoring_snapshots DROP COLUMN {col}"))

            kpi_cols = _column_names(engine, "farm_monitoring_kpi_results")
            for col in (
                "data_quality_points",
                "kpi_points",
                "point_weight",
                "combined_points",
            ):
                if col in kpi_cols:
                    conn.execute(text(f"ALTER TABLE farm_monitoring_kpi_results DROP COLUMN {col}"))
    except SQLAlchemyError as exc:
        raise RuntimeError(f"[{MIGRATION_ID}] down() failed: {exc}") from exc
