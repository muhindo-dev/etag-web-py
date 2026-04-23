"""Migration runner — Laravel-style migrate/rollback/status for Python.

Usage (CLI):
    python -m db.runner migrate          # run all pending migrations
    python -m db.runner rollback         # roll back the last batch
    python -m db.runner status           # show applied / pending migrations
    python -m db.runner fresh            # drop all internal tables then re-migrate
    python -m db.runner migrate --dry    # print what would run, do nothing

Architecture
------------
Migrations are auto-discovered from ``db/migrations/`` by filename prefix
(e.g. ``0001_create_…``, ``0002_add_…``).  Applied migrations are tracked in
a lightweight ``_python_migrations`` table that is created automatically on
first use.

This table lives in the same MySQL database as the Laravel tables but uses a
name-prefix that avoids any collision with Laravel's ``migrations`` table.
"""

from __future__ import annotations

import importlib
import re
import sys
from datetime import datetime, timezone
from pathlib import Path
from typing import Optional

from sqlalchemy import (
    Column,
    DateTime,
    Integer,
    String,
    Table,
    MetaData,
    inspect,
    text,
)
from sqlalchemy.engine import Engine

from config.db import create_db_engine


# ---------------------------------------------------------------------------
# Migration tracking table (managed entirely by the runner)
# ---------------------------------------------------------------------------
_TRACKER_TABLE_NAME = "_python_migrations"
_MIGRATIONS_DIR = Path(__file__).parent / "migrations"
_MIGRATION_FILENAME_RE = re.compile(r"^(\d{4})_.+\.py$")

_tracker_meta = MetaData()
_tracker_table = Table(
    _TRACKER_TABLE_NAME,
    _tracker_meta,
    Column("id", Integer, primary_key=True, autoincrement=True),
    Column("migration", String(255), nullable=False, unique=True),
    Column("batch", Integer, nullable=False, default=1),
    Column("applied_at", DateTime, nullable=False),
)


def _ensure_tracker(engine: Engine) -> None:
    """Create the tracking table if it does not yet exist."""
    _tracker_meta.create_all(engine, tables=[_tracker_table], checkfirst=True)


def _applied_migrations(engine: Engine) -> dict[str, int]:
    """Return {migration_name: batch} for all already-applied migrations."""
    _ensure_tracker(engine)
    with engine.connect() as conn:
        rows = conn.execute(_tracker_table.select().order_by(_tracker_table.c.batch)).mappings()
        return {row["migration"]: row["batch"] for row in rows}


def _current_batch(engine: Engine) -> int:
    """Return the highest batch number that has been applied (0 if none)."""
    applied = _applied_migrations(engine)
    return max(applied.values(), default=0)


def _discover_migrations() -> list[str]:
    """Return migration module names in ascending order (by 4-digit prefix)."""
    names: list[str] = []
    for path in sorted(_MIGRATIONS_DIR.glob("*.py")):
        if _MIGRATION_FILENAME_RE.match(path.name) and path.stem != "__init__":
            names.append(path.stem)
    return names


def _load_migration(name: str):
    """Import and return a migration module by stem name."""
    module_path = f"db.migrations.{name}"
    return importlib.import_module(module_path)


# ---------------------------------------------------------------------------
# Public commands
# ---------------------------------------------------------------------------

def migrate(engine: Optional[Engine] = None, dry: bool = False) -> None:
    """Run all pending migrations in order."""
    engine = engine or create_db_engine()
    applied = _applied_migrations(engine)
    pending = [m for m in _discover_migrations() if m not in applied]

    if not pending:
        print("Nothing to migrate — all migrations are up to date.")
        return

    batch = _current_batch(engine) + 1
    print(f"Running {len(pending)} migration(s) in batch {batch}…")

    for name in pending:
        if dry:
            print(f"  [DRY] would apply: {name}")
            continue
        mod = _load_migration(name)
        try:
            mod.up(engine)
            with engine.begin() as conn:
                conn.execute(
                    _tracker_table.insert().values(
                        migration=name,
                        batch=batch,
                        applied_at=datetime.now(timezone.utc).replace(tzinfo=None),
                    )
                )
            print(f"  ✓ Migrated:  {name}")
        except Exception as exc:
            print(f"  ✗ FAILED:    {name}  →  {exc}", file=sys.stderr)
            raise


def rollback(engine: Optional[Engine] = None, dry: bool = False) -> None:
    """Roll back the last batch of migrations."""
    engine = engine or create_db_engine()
    applied = _applied_migrations(engine)

    if not applied:
        print("Nothing to roll back.")
        return

    batch = _current_batch(engine)
    to_rollback = [name for name, b in applied.items() if b == batch]
    to_rollback.sort(reverse=True)  # reverse order for safe teardown

    print(f"Rolling back batch {batch}: {len(to_rollback)} migration(s)…")

    for name in to_rollback:
        if dry:
            print(f"  [DRY] would roll back: {name}")
            continue
        mod = _load_migration(name)
        try:
            mod.down(engine)
            with engine.begin() as conn:
                conn.execute(
                    _tracker_table.delete().where(_tracker_table.c.migration == name)
                )
            print(f"  ✓ Rolled back: {name}")
        except Exception as exc:
            print(f"  ✗ FAILED:      {name}  →  {exc}", file=sys.stderr)
            raise


def fresh(engine: Optional[Engine] = None) -> None:
    """Drop all tracked tables then re-run all migrations (destructive!)."""
    engine = engine or create_db_engine()
    applied = _applied_migrations(engine)

    # Roll back all applied in reverse order
    for name in sorted(applied, reverse=True):
        mod = _load_migration(name)
        try:
            mod.down(engine)
        except Exception:
            pass  # Best-effort teardown

    # Wipe tracker
    with engine.begin() as conn:
        conn.execute(text(f"DELETE FROM {_TRACKER_TABLE_NAME}"))

    print("Dropped all tracked tables.  Re-migrating…")
    migrate(engine)


def status(engine: Optional[Engine] = None) -> None:
    """Print a status table of all discovered migrations."""
    engine = engine or create_db_engine()
    applied = _applied_migrations(engine)
    all_migrations = _discover_migrations()

    print(f"\n{'Migration':<55} {'Status':<12} {'Batch':>5}")
    print("-" * 75)
    for name in all_migrations:
        if name in applied:
            batch = applied[name]
            print(f"  {name:<53} {'Applied':<12} {batch:>5}")
        else:
            print(f"  {name:<53} {'Pending':<12} {'—':>5}")
    print()


# ---------------------------------------------------------------------------
# CLI entry point
# ---------------------------------------------------------------------------

if __name__ == "__main__":
    command = sys.argv[1] if len(sys.argv) > 1 else "migrate"
    dry_run = "--dry" in sys.argv

    commands = {
        "migrate": lambda: migrate(dry=dry_run),
        "rollback": lambda: rollback(dry=dry_run),
        "fresh": fresh,
        "status": status,
    }

    if command not in commands:
        print(f"Unknown command '{command}'.  Available: {', '.join(commands)}", file=sys.stderr)
        sys.exit(1)

    commands[command]()
