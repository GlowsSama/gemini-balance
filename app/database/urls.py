"""Database URL builders kept separate from connection side effects."""

from typing import Any
from urllib.parse import quote


def build_postgresql_urls(config: Any) -> tuple[str, str]:
    """Return SQLAlchemy sync and databases/asyncpg PostgreSQL URLs."""
    user = quote(config.PGSQL_USER, safe="")
    password = quote(config.PGSQL_PASSWORD, safe="")
    database = quote(config.PGSQL_DATABASE, safe="")
    authority = f"{user}:{password}@{config.PGSQL_HOST}:{config.PGSQL_PORT}/{database}"

    sync_url = f"postgresql+psycopg2://{authority}"
    async_url = f"postgresql+asyncpg://{authority}"

    ssl_mode = (getattr(config, "PGSQL_SSL_MODE", "") or "").strip().lower()
    if ssl_mode:
        sync_url += f"?sslmode={quote(ssl_mode, safe='')}"
        # The databases asyncpg backend only normalizes boolean ssl values.
        # Keep the full mode for psycopg2 and use a supported boolean here.
        async_url += "?ssl=false" if ssl_mode == "disable" else "?ssl=true"

    return sync_url, async_url
