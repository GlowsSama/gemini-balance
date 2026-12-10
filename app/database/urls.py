"""Database URL builders kept separate from connection side effects."""

from pathlib import Path
from typing import Any
from urllib.parse import quote


def build_sqlite_urls(config: Any) -> tuple[str, str]:
    """Return SQLite URLs and ensure the configured data directory exists."""
    database_name = str(config.SQLITE_DATABASE).strip()
    database_path = Path(database_name)
    if not database_name or database_path.is_absolute() or ".." in database_path.parts:
        raise ValueError("SQLITE_DATABASE must be a relative path under data/")

    data_dir = Path("data")
    data_dir.mkdir(exist_ok=True)
    db_path = data_dir / database_path
    db_path.parent.mkdir(parents=True, exist_ok=True)
    url = f"sqlite:///{db_path}"
    return url, url


def build_mysql_urls(config: Any) -> tuple[str, str]:
    """Return SQLAlchemy sync and databases/async MySQL URLs."""
    user = quote(str(config.MYSQL_USER), safe="")
    password = quote(str(config.MYSQL_PASSWORD), safe="")
    database = quote(str(config.MYSQL_DATABASE), safe="")
    socket_path = str(getattr(config, "MYSQL_SOCKET", "") or "").strip()
    if socket_path:
        authority = f"{user}:{password}@/{database}?unix_socket={quote(socket_path, safe='')}"
    else:
        authority = (
            f"{user}:{password}@{config.MYSQL_HOST}:{config.MYSQL_PORT}/{database}"
        )
    url = f"mysql+pymysql://{authority}"
    return url, url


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


def build_database_urls(config: Any) -> tuple[str, str]:
    """Build the configured database URLs without creating connections."""
    database_type = str(config.DATABASE_TYPE).strip().lower()
    if database_type == "sqlite":
        return build_sqlite_urls(config)
    if database_type == "mysql":
        return build_mysql_urls(config)
    if database_type == "postgresql":
        return build_postgresql_urls(config)
    raise ValueError(
        "Unsupported database type. Please set DATABASE_TYPE to "
        "'sqlite', 'mysql', or 'postgresql'."
    )
