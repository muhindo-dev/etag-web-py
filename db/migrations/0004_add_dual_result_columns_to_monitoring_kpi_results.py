"""Migration: 0004_add_dual_result_columns_to_monitoring_kpi_results

Adds dual-result persistence columns so each KPI row stores:
- data quality outcome
- KPI-threshold outcome
- combined outcome
"""

from __future__ import annotations

from sqlalchemy import Engine, inspect, text
from sqlalchemy.exc import SQLAlchemyError


MIGRATION_ID = "0004"
DESCRIPTION = "add_dual_result_columns_to_monitoring_kpi_results"


def _column_names(engine: Engine, table_name: str) -> set[str]:
	inspector = inspect(engine)
	return {col["name"] for col in inspector.get_columns(table_name)}


def _index_names(engine: Engine, table_name: str) -> set[str]:
	inspector = inspect(engine)
	return {idx["name"] for idx in inspector.get_indexes(table_name)}


def up(engine: Engine) -> None:
	"""Apply migration: add dual-result columns/indexes if absent."""
	table_name = "farm_monitoring_kpi_results"
	columns = _column_names(engine, table_name)

	alter_sql: list[str] = []
	if "combined_status" not in columns:
		alter_sql.append("ADD COLUMN combined_status VARCHAR(20) NULL")
	if "data_quality_status" not in columns:
		alter_sql.append("ADD COLUMN data_quality_status VARCHAR(20) NULL")
	if "data_quality_message" not in columns:
		alter_sql.append("ADD COLUMN data_quality_message TEXT NULL")
	if "kpi_status" not in columns:
		alter_sql.append("ADD COLUMN kpi_status VARCHAR(20) NULL")
	if "kpi_message" not in columns:
		alter_sql.append("ADD COLUMN kpi_message TEXT NULL")

	if alter_sql:
		sql = f"ALTER TABLE {table_name} " + ", ".join(alter_sql)
		with engine.begin() as conn:
			conn.execute(text(sql))

	index_names = _index_names(engine, table_name)
	index_sql = {
		"ix_fmkr_combined_status": "CREATE INDEX ix_fmkr_combined_status ON farm_monitoring_kpi_results (combined_status)",
		"ix_fmkr_data_quality_status": "CREATE INDEX ix_fmkr_data_quality_status ON farm_monitoring_kpi_results (data_quality_status)",
		"ix_fmkr_kpi_status": "CREATE INDEX ix_fmkr_kpi_status ON farm_monitoring_kpi_results (kpi_status)",
	}
	with engine.begin() as conn:
		for name, stmt in index_sql.items():
			if name not in index_names:
				conn.execute(text(stmt))


def down(engine: Engine) -> None:
	"""Revert migration: drop dual-result columns/indexes if present."""
	table_name = "farm_monitoring_kpi_results"

	try:
		index_names = _index_names(engine, table_name)
		with engine.begin() as conn:
			for index_name in (
				"ix_fmkr_combined_status",
				"ix_fmkr_data_quality_status",
				"ix_fmkr_kpi_status",
			):
				if index_name in index_names:
					conn.execute(text(f"DROP INDEX {index_name} ON {table_name}"))

		columns = _column_names(engine, table_name)
		drops: list[str] = []
		for column_name in (
			"combined_status",
			"data_quality_status",
			"data_quality_message",
			"kpi_status",
			"kpi_message",
		):
			if column_name in columns:
				drops.append(f"DROP COLUMN {column_name}")

		if drops:
			sql = f"ALTER TABLE {table_name} " + ", ".join(drops)
			with engine.begin() as conn:
				conn.execute(text(sql))
	except SQLAlchemyError as exc:
		raise RuntimeError(f"[{MIGRATION_ID}] down() failed: {exc}") from exc
