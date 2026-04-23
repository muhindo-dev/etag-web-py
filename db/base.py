"""Shared SQLAlchemy declarative base for all internal ORM models.

Usage:
    from db.base import Base

    class MyModel(Base):
        __tablename__ = "my_table"
        ...
"""

from __future__ import annotations

from sqlalchemy.orm import DeclarativeBase


class Base(DeclarativeBase):
    """Project-wide declarative base.

    All internal Python-managed tables (e.g. farm monitoring profiles)
    inherit from this class.  The pre-existing Laravel MySQL tables are
    accessed via raw SQLAlchemy `text()` queries in ``data_access/`` and
    do NOT inherit from this base — that avoids any risk of accidentally
    altering production schema.
    """
