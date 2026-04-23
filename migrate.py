#!/usr/bin/env python3
"""Top-level CLI entry point for database migrations.

Usage:
    python migrate.py                  # same as: python migrate.py migrate
    python migrate.py migrate          # run all pending migrations
    python migrate.py migrate --dry    # dry-run (print only, no changes)
    python migrate.py rollback         # roll back the last batch
    python migrate.py rollback --dry
    python migrate.py fresh            # drop all Python-managed tables & re-migrate
    python migrate.py status           # show applied / pending migrations
"""

from db.runner import migrate, rollback, fresh, status  # noqa: F401
import sys

if __name__ == "__main__":
    from db import runner as _r
    _r.__name__ = "__main__"
    import runpy
    runpy.run_module("db.runner", run_name="__main__", alter_sys=True)
