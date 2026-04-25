"""Migration: 0003_create_monitoring_kpi_config_tables

Creates normalized configuration tables for rebuilt farm monitoring:
- farm_monitoring_kpi_settings
- farm_monitoring_issue_resolutions
"""

from __future__ import annotations

from sqlalchemy import Engine
from sqlalchemy.exc import SQLAlchemyError

from db.base import Base
from db.models import FarmMonitoringIssueResolution, FarmMonitoringKpiSetting  # noqa: F401


MIGRATION_ID = "0003"
DESCRIPTION = "create_monitoring_kpi_config_tables"


def up(engine: Engine) -> None:
    """Apply migration: create monitoring KPI config tables if absent."""
    Base.metadata.create_all(
        engine,
        tables=[
            FarmMonitoringKpiSetting.__table__,
            FarmMonitoringIssueResolution.__table__,
        ],
        checkfirst=True,
    )


def down(engine: Engine) -> None:
    """Revert migration: drop monitoring KPI config tables if they exist."""
    try:
        FarmMonitoringIssueResolution.__table__.drop(engine, checkfirst=True)
        FarmMonitoringKpiSetting.__table__.drop(engine, checkfirst=True)
    except SQLAlchemyError as exc:
        raise RuntimeError(f"[{MIGRATION_ID}] down() failed: {exc}") from exc
