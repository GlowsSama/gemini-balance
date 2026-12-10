"""Database selection, connection checks, and application-level migration."""

from __future__ import annotations

import asyncio
import errno
from pathlib import Path
from typing import Any, Dict, Mapping
from urllib.parse import quote, quote_plus

from pydantic import BaseModel
from sqlalchemy import create_engine, inspect, select, text
from sqlalchemy.engine import Engine

from app.config.config import Settings, settings
from app.database.connection import engine
from app.database.models import Base
from app.database.startup_config import (
    DATABASE_SECRET_FIELDS,
    DATABASE_SETTING_FIELDS,
    MASKED_SECRET,
    get_database_config_path,
    load_database_config,
    remove_database_config,
    save_database_config,
)
from app.database.urls import build_database_urls
from app.log.logger import get_config_routes_logger

logger = get_config_routes_logger()


class DatabaseMigrationError(RuntimeError):
    """A migration failure that is safe to show to an administrator."""


class DatabaseConfigPayload(BaseModel):
    """The deployment-level database fields accepted by the database panel."""

    DATABASE_TYPE: str
    SQLITE_DATABASE: str = "default_db"
    MYSQL_HOST: str = ""
    MYSQL_PORT: int = 3306
    MYSQL_USER: str = ""
    MYSQL_PASSWORD: str | None = None
    MYSQL_DATABASE: str = ""
    MYSQL_SOCKET: str = ""
    PGSQL_HOST: str = ""
    PGSQL_PORT: int = 5432
    PGSQL_USER: str = ""
    PGSQL_PASSWORD: str | None = None
    PGSQL_DATABASE: str = ""
    PGSQL_SSL_MODE: str = ""


def _current_config() -> Settings:
    """Return a validated snapshot of the active settings."""
    return Settings(_env_file=None, **settings.model_dump())


def _safe_error(error: Exception, *configs: Settings) -> str:
    """Remove configured credentials from an exception before logging/returning."""
    message = str(error)
    for config in configs:
        for field in DATABASE_SECRET_FIELDS:
            value = getattr(config, field, "") or ""
            if not value:
                continue
            message = message.replace(value, "***")
            message = message.replace(quote(value, safe=""), "***")
            message = message.replace(quote_plus(value), "***")
    return message


def _startup_config_write_error(error: Exception) -> str | None:
    """Return an actionable message when the data volume is not writable."""
    if isinstance(error, OSError) and error.errno in {
        errno.EACCES,
        errno.EPERM,
        errno.EROFS,
    }:
        return (
            "数据库配置保存失败：/app/data 不可写。请将宿主机数据目录所有者设为 "
            "10001:10001，并确认容器用户具有写权限。"
        )
    return None


def _identity(config: Settings) -> tuple[Any, ...]:
    """Return a credential-free identity for comparing two database targets."""
    database_type = config.DATABASE_TYPE
    if database_type == "sqlite":
        path = (Path("data") / config.SQLITE_DATABASE).expanduser().resolve()
        return database_type, str(path)
    if database_type == "mysql":
        return (
            database_type,
            config.MYSQL_SOCKET or "",
            config.MYSQL_HOST,
            config.MYSQL_PORT,
            config.MYSQL_USER,
            config.MYSQL_DATABASE,
        )
    return (
        database_type,
        config.PGSQL_HOST,
        config.PGSQL_PORT,
        config.PGSQL_USER,
        config.PGSQL_DATABASE,
    )


def _startup_payload(config: Settings) -> Dict[str, Any]:
    """Serialize only deployment-level fields for data/database.json."""
    payload = config.model_dump()
    if config.DATABASE_TYPE == "postgresql":
        fields = {
            "DATABASE_TYPE",
            "PGSQL_HOST",
            "PGSQL_PORT",
            "PGSQL_USER",
            "PGSQL_PASSWORD",
            "PGSQL_DATABASE",
            "PGSQL_SSL_MODE",
        }
    elif config.DATABASE_TYPE == "mysql":
        fields = {
            "DATABASE_TYPE",
            "MYSQL_HOST",
            "MYSQL_PORT",
            "MYSQL_USER",
            "MYSQL_PASSWORD",
            "MYSQL_DATABASE",
            "MYSQL_SOCKET",
        }
    else:
        fields = {"DATABASE_TYPE", "SQLITE_DATABASE"}
    return {key: payload[key] for key in fields if key in payload}


class DatabaseConfigService:
    """Manage the persistent database target without exposing credentials."""

    COPY_BATCH_SIZE = 1000

    @staticmethod
    def resolve_target(
        payload: DatabaseConfigPayload | Mapping[str, Any] | None = None,
    ) -> Settings:
        """Merge a form payload with the active settings and validate it."""
        current = _current_config()
        raw = (
            payload.model_dump(exclude_none=True)
            if isinstance(payload, DatabaseConfigPayload)
            else dict(payload or {})
        )
        candidate = current.model_dump()

        for key, value in raw.items():
            if key in DATABASE_SETTING_FIELDS:
                candidate[key] = value

        target_type = str(candidate.get("DATABASE_TYPE", "")).strip().lower()
        candidate["DATABASE_TYPE"] = target_type

        # A blank password field means "keep the active password" when the
        # administrator edits the currently selected backend. This makes the
        # masked WebUI field safe to submit unchanged.
        for field in DATABASE_SECRET_FIELDS:
            value = candidate.get(field)
            if target_type == current.DATABASE_TYPE and (
                value is None or value == "" or value == MASKED_SECRET
            ):
                candidate[field] = getattr(current, field)

        return Settings(_env_file=None, **candidate)

    @staticmethod
    def _test_connection_sync(config: Settings) -> None:
        sync_url, _ = build_database_urls(config)
        target_engine = create_engine(sync_url, pool_pre_ping=True)
        try:
            with target_engine.connect() as connection:
                connection.execute(text("SELECT 1"))
        finally:
            target_engine.dispose()

    @staticmethod
    async def test_connection(
        payload: DatabaseConfigPayload | Mapping[str, Any] | None = None,
    ) -> Dict[str, Any]:
        target = DatabaseConfigService.resolve_target(payload)
        try:
            await asyncio.to_thread(
                DatabaseConfigService._test_connection_sync, target
            )
        except Exception as exc:
            safe_message = _safe_error(exc, target, settings)
            logger.warning(
                "Database connection test failed for %s: %s",
                target.DATABASE_TYPE,
                safe_message,
            )
            raise DatabaseMigrationError(
                f"数据库连接测试失败: {safe_message}"
            ) from exc

        return {
            "success": True,
            "database_type": target.DATABASE_TYPE,
            "message": "数据库连接成功",
        }

    @staticmethod
    def get_config() -> Dict[str, Any]:
        """Return the active database configuration with secrets masked."""
        current = _current_config()
        payload = {
            field: getattr(current, field)
            for field in DATABASE_SETTING_FIELDS
        }
        payload["MYSQL_PASSWORD"] = (
            MASKED_SECRET if current.MYSQL_PASSWORD else ""
        )
        payload["PGSQL_PASSWORD"] = (
            MASKED_SECRET if current.PGSQL_PASSWORD else ""
        )
        payload["MYSQL_PASSWORD_SET"] = bool(current.MYSQL_PASSWORD)
        payload["PGSQL_PASSWORD_SET"] = bool(current.PGSQL_PASSWORD)
        payload["CONFIG_SOURCE"] = (
            "startup_file"
            if get_database_config_path().exists()
            else "environment"
        )
        saved_payload = load_database_config()
        saved_target = None
        if saved_payload:
            try:
                saved_target = Settings(_env_file=None, **saved_payload)
            except Exception:
                saved_target = None
        payload["SAVED_DATABASE_TYPE"] = (
            saved_target.DATABASE_TYPE if saved_target else None
        )
        payload["RESTART_REQUIRED"] = bool(
            saved_target and _identity(saved_target) != _identity(current)
        )
        return payload

    @staticmethod
    def save_config(
        payload: DatabaseConfigPayload | Mapping[str, Any] | None = None,
    ) -> Dict[str, Any]:
        """Save a target after testing it; no data is copied by this method."""
        target = DatabaseConfigService.resolve_target(payload)
        try:
            DatabaseConfigService._test_connection_sync(target)
            save_database_config(_startup_payload(target))
        except DatabaseMigrationError:
            raise
        except Exception as exc:
            safe_message = _safe_error(exc, target, settings)
            logger.error(
                "Database configuration save failed for %s: %s",
                target.DATABASE_TYPE,
                safe_message,
            )
            write_error = _startup_config_write_error(exc)
            if write_error:
                raise DatabaseMigrationError(write_error) from exc
            raise DatabaseMigrationError(
                f"数据库配置保存失败: {safe_message}"
            ) from exc
        return {
            "success": True,
            "database_type": target.DATABASE_TYPE,
            "restart_required": True,
            "migration_recommended": _identity(target) != _identity(settings),
            "message": "数据库配置已保存，重启服务后生效。",
        }

    @staticmethod
    def _copy_database_sync(
        target: Settings,
    ) -> Dict[str, int]:
        """Copy the current application tables into an empty target database."""
        if _identity(target) == _identity(settings):
            raise DatabaseMigrationError("目标数据库与当前数据库相同，无需迁移。")

        sync_url, _ = build_database_urls(target)
        target_engine: Engine = create_engine(sync_url, pool_pre_ping=True)
        source_engine = engine
        target_created = False
        copied: Dict[str, int] = {}
        try:
            existing_tables = inspect(target_engine).get_table_names()
            if existing_tables:
                raise DatabaseMigrationError(
                    "目标数据库不是空库。请先备份并使用一个空数据库，"
                    "迁移接口不会覆盖已有表。"
                )

            Base.metadata.create_all(target_engine)
            target_created = True
            source_tables = set(inspect(source_engine).get_table_names())

            with source_engine.connect() as source_connection:
                with target_engine.begin() as target_connection:
                    for table in Base.metadata.sorted_tables:
                        if table.name not in source_tables:
                            continue
                        statement = select(table)
                        if table.name == "t_settings":
                            statement = statement.where(
                                table.c.key.not_in(DATABASE_SETTING_FIELDS)
                            )
                        result = source_connection.execution_options(
                            stream_results=True
                        ).execute(statement).mappings()
                        copied_count = 0
                        for partition in result.partitions(DatabaseConfigService.COPY_BATCH_SIZE):
                            rows = [dict(row) for row in partition]
                            if not rows:
                                continue
                            target_connection.execute(table.insert(), rows)
                            copied_count += len(rows)
                        copied[table.name] = copied_count
                    DatabaseConfigService._reset_postgresql_sequences(
                        target_engine,
                        target_connection,
                    )
        except Exception:
            if target_created:
                try:
                    with target_engine.begin() as cleanup_connection:
                        for table in reversed(Base.metadata.sorted_tables):
                            table.drop(cleanup_connection, checkfirst=True)
                except Exception as cleanup_error:
                    logger.warning(
                        "Failed to clean up target tables after migration failure: %s",
                        _safe_error(cleanup_error, target, settings),
                    )
            raise
        finally:
            target_engine.dispose()

        return copied

    @staticmethod
    def _reset_postgresql_sequences(
        target_engine: Engine,
        target_connection: Any,
    ) -> None:
        """Advance PostgreSQL identity sequences after explicit-ID inserts."""
        if target_engine.dialect.name != "postgresql":
            return

        preparer = target_engine.dialect.identifier_preparer
        for table in Base.metadata.sorted_tables:
            primary_keys = list(table.primary_key.columns)
            if len(primary_keys) != 1:
                continue
            primary_key = primary_keys[0]
            if not primary_key.autoincrement:
                continue

            sequence_name = target_connection.execute(
                text(
                    "SELECT pg_get_serial_sequence(:table_name, :column_name)"
                ),
                {
                    "table_name": table.name,
                    "column_name": primary_key.name,
                },
            ).scalar()
            if not sequence_name:
                continue

            table_sql = preparer.quote(table.name)
            column_sql = preparer.quote(primary_key.name)
            target_connection.execute(
                text(
                    f"SELECT setval("
                    f"CAST(:sequence_name AS regclass), "
                    f"COALESCE(MAX({column_sql}), 1), "
                    f"MAX({column_sql}) IS NOT NULL"
                    f") FROM {table_sql}"
                ),
                {"sequence_name": sequence_name},
            )

    @staticmethod
    def _drop_target_tables_sync(target: Settings) -> None:
        """Remove tables created by a migration that could not be committed."""
        sync_url, _ = build_database_urls(target)
        target_engine = create_engine(sync_url, pool_pre_ping=True)
        try:
            with target_engine.begin() as target_connection:
                for table in reversed(Base.metadata.sorted_tables):
                    table.drop(target_connection, checkfirst=True)
        finally:
            target_engine.dispose()

    @staticmethod
    async def migrate(
        payload: DatabaseConfigPayload | Mapping[str, Any] | None = None,
    ) -> Dict[str, Any]:
        """Copy application data to an empty target and persist its startup config."""
        target = DatabaseConfigService.resolve_target(payload)
        try:
            copied = await asyncio.to_thread(
                DatabaseConfigService._copy_database_sync, target
            )
            try:
                save_database_config(_startup_payload(target))
            except Exception as save_error:
                try:
                    await asyncio.to_thread(
                        DatabaseConfigService._drop_target_tables_sync, target
                    )
                except Exception as cleanup_exc:
                    logger.error(
                        "Database migration cleanup failed for %s: %s",
                        target.DATABASE_TYPE,
                        _safe_error(cleanup_exc, target, settings),
                    )
                write_error = _startup_config_write_error(save_error)
                if write_error:
                    raise DatabaseMigrationError(write_error) from save_error
                raise
        except DatabaseMigrationError:
            raise
        except Exception as exc:
            safe_message = _safe_error(exc, target, settings)
            logger.error(
                "Database migration failed for %s: %s",
                target.DATABASE_TYPE,
                safe_message,
            )
            raise DatabaseMigrationError(
                f"数据库迁移失败: {safe_message}"
            ) from exc

        return {
            "success": True,
            "database_type": target.DATABASE_TYPE,
            "tables": copied,
            "restart_required": True,
            "message": "数据迁移完成，数据库配置已保存。重启服务后切换生效。",
        }

    @staticmethod
    def reset_to_environment() -> Dict[str, Any]:
        """Remove the startup override so the next boot uses env/.env values."""
        removed = remove_database_config()
        return {
            "success": True,
            "removed": removed,
            "restart_required": True,
            "message": (
                "已恢复环境变量配置，重启服务后生效。"
                if removed
                else "当前没有 WebUI 数据库覆盖配置，重启服务后继续使用环境变量。"
            ),
        }
