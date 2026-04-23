"""Simple command-line health check for analytics database connectivity."""

from __future__ import annotations

from sqlalchemy import text

from config.db import create_db_engine
from config.settings import get_settings


def main() -> None:
    settings = get_settings()
    engine = create_db_engine()
    with engine.connect() as connection:
        current_time = connection.execute(text("SELECT NOW()")).scalar_one()
        database_name = connection.execute(text("SELECT DATABASE()")).scalar_one()
    print(f"Connected to {database_name} at {current_time}")
    print(f"Application: {settings.app_name}")


if __name__ == "__main__":
    main()