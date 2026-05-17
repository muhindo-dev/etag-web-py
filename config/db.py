"""Database connection manager with socket-first and TCP fallback support."""

from __future__ import annotations

import logging
import time
from contextlib import contextmanager
from functools import lru_cache

from sqlalchemy import create_engine, event, text
from sqlalchemy.engine import Engine
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session, sessionmaker

from config.settings import get_settings

_slow_query_logger = logging.getLogger("ulits.slow_queries")
_SLOW_QUERY_MS = 100


def _register_slow_query_listener(engine: Engine) -> None:
    """Attach before/after execute listeners to log queries slower than _SLOW_QUERY_MS."""

    @event.listens_for(engine, "before_cursor_execute")
    def _before(conn, cursor, statement, parameters, context, executemany):
        conn.info.setdefault("_qstart", []).append(time.monotonic())

    @event.listens_for(engine, "after_cursor_execute")
    def _after(conn, cursor, statement, parameters, context, executemany):
        starts = conn.info.get("_qstart")
        if not starts:
            return
        elapsed_ms = (time.monotonic() - starts.pop()) * 1000
        if elapsed_ms > _SLOW_QUERY_MS:
            _slow_query_logger.warning(
                "Slow query %.1f ms: %.300s",
                elapsed_ms,
                statement.replace("\n", " "),
            )


def _build_url(use_fallback: bool = False) -> str:
    settings = get_settings()
    host = settings.db_tcp_fallback_host if use_fallback else settings.db_host
    port = settings.db_tcp_fallback_port if use_fallback else settings.db_port
    return (
        f"{settings.db_dialect}://{settings.db_username}:{settings.db_password}"
        f"@{host}:{port}/{settings.db_database}"
    )


def _build_connect_args(use_fallback: bool = False) -> dict:
    settings = get_settings()
    if not use_fallback and settings.db_socket:
        return {"unix_socket": settings.db_socket}
    return {}


@lru_cache(maxsize=1)
def create_db_engine() -> Engine:
    settings = get_settings()
    engine_errors: list[str] = []

    for use_fallback in (False, True):
        try:
            engine = create_engine(
                _build_url(use_fallback=use_fallback),
                pool_pre_ping=settings.db_pool_pre_ping,
                pool_recycle=settings.db_pool_recycle,
                pool_size=10,
                max_overflow=20,
                pool_timeout=30,
                connect_args=_build_connect_args(use_fallback=use_fallback),
            )
            with engine.connect() as connection:
                connection.execute(text("SELECT 1"))
            _register_slow_query_listener(engine)
            return engine
        except SQLAlchemyError as exc:
            engine_errors.append(str(exc))

    joined = " | ".join(engine_errors)
    raise RuntimeError(f"Unable to connect to database using socket or TCP fallback: {joined}")


@lru_cache(maxsize=1)
def get_session_factory() -> sessionmaker:
    engine = create_db_engine()
    return sessionmaker(bind=engine, autoflush=False, autocommit=False, future=True)


@contextmanager
def get_session() -> Session:
    """Yield a read-write session. Rolls back on exception; caller must commit writes."""
    session_factory = get_session_factory()
    session = session_factory()
    try:
        yield session
    except Exception:
        session.rollback()
        raise
    finally:
        session.close()


@contextmanager
def transaction() -> Session:
    """Yield a session that auto-commits on clean exit and rolls back on exception.

    Use for all multi-step writes so the transaction boundary is explicit and
    a forgotten session.commit() cannot silently discard data.

    Example::

        with transaction() as session:
            session.add(record_a)
            session.add(record_b)
            # committed atomically on exit — no explicit session.commit() needed
    """
    session_factory = get_session_factory()
    session = session_factory()
    try:
        yield session
        session.commit()
    except Exception:
        session.rollback()
        raise
    finally:
        session.close()