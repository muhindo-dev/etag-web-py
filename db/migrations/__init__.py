"""db/migrations package.

Each migration is a Python module that provides two callables:
    up(engine)   — apply the migration (idempotent CREATE TABLE … IF NOT EXISTS)
    down(engine) — revert the migration (DROP TABLE IF EXISTS)

The MigrationRunner in runner.py discovers, orders, and executes them.
"""
