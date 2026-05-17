"""Centralized environment-backed settings for the analytics platform."""

from __future__ import annotations

import os
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path

from dotenv import load_dotenv


BASE_DIR = Path(__file__).resolve().parent.parent
load_dotenv(BASE_DIR / ".env")


def _get_bool(name: str, default: bool) -> bool:
    value = os.getenv(name)
    if value is None:
        return default
    return value.strip().lower() in {"1", "true", "yes", "on"}


def _get_int(name: str, default: int) -> int:
    value = os.getenv(name)
    if value is None or value == "":
        return default
    return int(value)


@dataclass(frozen=True)
class Settings:
    app_env: str
    app_name: str
    app_debug: bool
    db_dialect: str
    db_host: str
    db_port: int
    db_database: str
    db_username: str
    db_password: str
    db_socket: str
    db_tcp_fallback_host: str
    db_tcp_fallback_port: int
    db_pool_pre_ping: bool
    db_pool_recycle: int
    output_dir: Path
    log_level: str


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    output_dir = Path(os.getenv("OUTPUT_DIR", str(BASE_DIR / "outputs"))).resolve()
    return Settings(
        app_env=os.getenv("APP_ENV", "development"),
        app_name=os.getenv("APP_NAME", "U-LITS Python Analytics"),
        app_debug=_get_bool("APP_DEBUG", True),
        db_dialect=os.getenv("DB_DIALECT", "mysql+pymysql"),
        db_host=os.getenv("DB_HOST", "localhost"),
        db_port=_get_int("DB_PORT", 3306),
        db_database=os.getenv("DB_DATABASE", "etag"),
        db_username=os.getenv("DB_USERNAME", "root"),
        db_password=os.getenv("DB_PASSWORD", "root"),
        db_socket=os.getenv("DB_SOCKET", ""),
        db_tcp_fallback_host=os.getenv("DB_TCP_FALLBACK_HOST", "127.0.0.1"),
        db_tcp_fallback_port=_get_int("DB_TCP_FALLBACK_PORT", 8889),
        db_pool_pre_ping=_get_bool("DB_POOL_PRE_PING", True),
        db_pool_recycle=_get_int("DB_POOL_RECYCLE", 3600),
        output_dir=output_dir,
        log_level=os.getenv("LOG_LEVEL", "INFO"),
    )


def get_output_path(*parts: str) -> Path:
    """Return an absolute path inside the configured outputs directory.

    Creates the directory if it does not exist.  Every module that needs to
    write output files should call this instead of hard-coding a relative
    ``Path("outputs/...")`` so the project works regardless of the current
    working directory.

    Example::

        OUT = get_output_path("models")           # …/outputs/models/
        OUT = get_output_path("animal_face", "uploads")
        OUT = get_output_path()                   # …/outputs/  (root)
    """
    path = get_settings().output_dir.joinpath(*parts)
    path.mkdir(parents=True, exist_ok=True)
    return path