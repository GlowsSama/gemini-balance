"""Persistent database selection loaded before SQLAlchemy is initialized."""

from __future__ import annotations

import json
import os
import tempfile
from pathlib import Path
from typing import Any, Dict, Optional

DATABASE_SETTING_FIELDS = {
    "DATABASE_TYPE",
    "SQLITE_DATABASE",
    "MYSQL_HOST",
    "MYSQL_PORT",
    "MYSQL_USER",
    "MYSQL_PASSWORD",
    "MYSQL_DATABASE",
    "MYSQL_SOCKET",
    "PGSQL_HOST",
    "PGSQL_PORT",
    "PGSQL_USER",
    "PGSQL_PASSWORD",
    "PGSQL_DATABASE",
    "PGSQL_SSL_MODE",
}

DATABASE_SECRET_FIELDS = {"MYSQL_PASSWORD", "PGSQL_PASSWORD"}
MASKED_SECRET = "********"


def get_database_config_path() -> Path:
    """Return the startup database config path.

    The default lives under the application data directory so it can be
    persisted together with SQLite files. Deployments may override the path
    with DATABASE_CONFIG_FILE when their data directory is mounted elsewhere.
    """
    configured_path = os.getenv("DATABASE_CONFIG_FILE", "").strip()
    if configured_path:
        return Path(configured_path).expanduser()
    return Path("data") / "database.json"


def load_database_config(path: Optional[Path] = None) -> Dict[str, Any]:
    """Load and minimally validate the startup database config."""
    config_path = Path(path) if path is not None else get_database_config_path()
    if not config_path.exists():
        return {}

    try:
        payload = json.loads(config_path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise RuntimeError(
            f"Unable to read database config file: {config_path}"
        ) from exc

    if not isinstance(payload, dict):
        raise RuntimeError(f"Database config file must contain a JSON object: {config_path}")

    unknown_fields = sorted(set(payload) - DATABASE_SETTING_FIELDS)
    if unknown_fields:
        raise RuntimeError(
            "Unknown fields in database config file: " + ", ".join(unknown_fields)
        )

    database_type = payload.get("DATABASE_TYPE")
    if database_type is not None:
        if not isinstance(database_type, str):
            raise RuntimeError("DATABASE_TYPE in database config file must be a string")
        database_type = database_type.strip().lower()
        if database_type not in {"sqlite", "mysql", "postgresql"}:
            raise RuntimeError(
                "DATABASE_TYPE in database config file must be sqlite, mysql, or postgresql"
            )
        payload["DATABASE_TYPE"] = database_type

    return payload


def save_database_config(
    config: Dict[str, Any], path: Optional[Path] = None
) -> Path:
    """Atomically save a startup database config with owner-only permissions."""
    config_path = Path(path) if path is not None else get_database_config_path()
    unknown_fields = sorted(set(config) - DATABASE_SETTING_FIELDS)
    if unknown_fields:
        raise ValueError(
            "Unknown database config fields: " + ", ".join(unknown_fields)
        )

    config_path.parent.mkdir(parents=True, exist_ok=True)
    file_descriptor, temporary_name = tempfile.mkstemp(
        prefix=f".{config_path.name}.",
        suffix=".tmp",
        dir=str(config_path.parent),
    )
    try:
        os.fchmod(file_descriptor, 0o600)
        with os.fdopen(file_descriptor, "w", encoding="utf-8") as temporary_file:
            json.dump(config, temporary_file, ensure_ascii=False, indent=2)
            temporary_file.write("\n")
            temporary_file.flush()
            os.fsync(temporary_file.fileno())
        os.replace(temporary_name, config_path)
        config_path.chmod(0o600)
    except Exception:
        try:
            os.unlink(temporary_name)
        except FileNotFoundError:
            pass
        raise
    return config_path


def remove_database_config(path: Optional[Path] = None) -> bool:
    """Remove the startup database config, falling back to environment values."""
    config_path = Path(path) if path is not None else get_database_config_path()
    try:
        config_path.unlink()
        return True
    except FileNotFoundError:
        return False
