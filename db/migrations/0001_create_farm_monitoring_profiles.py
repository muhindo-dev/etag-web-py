"""Migration: 0001_create_farm_monitoring_profiles

Creates the ``farm_monitoring_profiles`` table that stores per-farm
benchmark KPIs used by the U-LITS monitoring engine.

up(engine)   — create table (idempotent)
down(engine) — drop table
"""

from __future__ import annotations

from sqlalchemy import Engine
from sqlalchemy.exc import SQLAlchemyError

from db.base import Base
from db.models import FarmMonitoringProfile  # noqa: F401 — ensures table is registered


MIGRATION_ID = "0001"
DESCRIPTION = "create_farm_monitoring_profiles"


def up(engine: Engine) -> None:
    """Apply migration: create farm_monitoring_profiles table if it does not exist."""
    Base.metadata.create_all(engine, tables=[FarmMonitoringProfile.__table__], checkfirst=True)


def down(engine: Engine) -> None:
    """Revert migration: drop farm_monitoring_profiles table if it exists."""
    try:
        FarmMonitoringProfile.__table__.drop(engine, checkfirst=True)
    except SQLAlchemyError as exc:
        raise RuntimeError(f"[{MIGRATION_ID}] down() failed: {exc}") from exc
