"""Migration: 0002_create_monitoring_runtime_tables

Creates runtime tables for persistent live monitoring:
- farm_monitoring_runs
- farm_monitoring_snapshots
- farm_monitoring_kpi_results
- farm_monitoring_alerts
"""

from __future__ import annotations

from sqlalchemy import Engine
from sqlalchemy.exc import SQLAlchemyError

from db.base import Base
from db.models import (  # noqa: F401
    FarmMonitoringAlert,
    FarmMonitoringKpiResult,
    FarmMonitoringRun,
    FarmMonitoringSnapshot,
)


MIGRATION_ID = "0002"
DESCRIPTION = "create_monitoring_runtime_tables"


def up(engine: Engine) -> None:
    """Apply migration: create all monitoring runtime tables."""
    Base.metadata.create_all(
        engine,
        tables=[
            FarmMonitoringRun.__table__,
            FarmMonitoringSnapshot.__table__,
            FarmMonitoringKpiResult.__table__,
            FarmMonitoringAlert.__table__,
        ],
        checkfirst=True,
    )


def down(engine: Engine) -> None:
    """Revert migration: drop monitoring runtime tables."""
    try:
        FarmMonitoringAlert.__table__.drop(engine, checkfirst=True)
        FarmMonitoringKpiResult.__table__.drop(engine, checkfirst=True)
        FarmMonitoringSnapshot.__table__.drop(engine, checkfirst=True)
        FarmMonitoringRun.__table__.drop(engine, checkfirst=True)
    except SQLAlchemyError as exc:
        raise RuntimeError(f"[{MIGRATION_ID}] down() failed: {exc}") from exc
