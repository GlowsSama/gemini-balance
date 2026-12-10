import asyncio
import os
import stat
import tempfile
import unittest
from datetime import datetime, timedelta
from pathlib import Path
from unittest.mock import patch

from pydantic import ValidationError
from sqlalchemy import create_engine, select

from app.config.config import Settings, settings
from app.database.connection import build_async_pool_options
from app.database.models import (
    Base,
    ErrorLog,
    FileRecord,
    FileState,
    RequestLog,
    Settings as SettingsModel,
)
from app.database.startup_config import (
    load_database_config,
    save_database_config,
)
from app.service.config.config_service import ConfigService
from app.service.config.database_config_service import (
    DatabaseConfigService,
    DatabaseMigrationError,
    _safe_error,
)


class DatabaseConfigTestBase(unittest.TestCase):
    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        self.previous_cwd = os.getcwd()
        os.chdir(self.temp_dir.name)

    def tearDown(self):
        os.chdir(self.previous_cwd)
        self.temp_dir.cleanup()

    def source_engine(self):
        source_path = Path(self.temp_dir.name) / "data" / "source.db"
        source_path.parent.mkdir(parents=True, exist_ok=True)
        source_engine = create_engine(f"sqlite:///{source_path}")
        Base.metadata.create_all(source_engine)

        now = datetime(2026, 12, 10, 12, 0, 0)
        with source_engine.begin() as connection:
            connection.execute(
                SettingsModel.__table__.insert(),
                [
                    {
                        "id": 7,
                        "key": "TIME_OUT",
                        "value": "42",
                        "description": "test",
                        "created_at": now,
                        "updated_at": now,
                    },
                    {
                        "id": 8,
                        "key": "PGSQL_PASSWORD",
                        "value": "must-not-migrate",
                        "description": "legacy secret",
                        "created_at": now,
                        "updated_at": now,
                    },
                ],
            )
            connection.execute(
                ErrorLog.__table__.insert(),
                [
                    {
                        "id": 3,
                        "gemini_key": "key-a",
                        "model_name": "gemini-test",
                        "error_type": "upstream",
                        "error_log": "failed",
                        "error_code": 500,
                        "request_msg": {"hello": "world"},
                        "request_time": now,
                    }
                ],
            )
            connection.execute(
                RequestLog.__table__.insert(),
                [
                    {
                        "id": 11,
                        "request_time": now,
                        "model_name": "gemini-test",
                        "api_key": "key-a",
                        "is_success": True,
                        "status_code": 200,
                        "latency_ms": 12,
                    }
                ],
            )
            connection.execute(
                FileRecord.__table__.insert(),
                [
                    {
                        "id": 5,
                        "name": "files/test-file",
                        "display_name": "test.txt",
                        "mime_type": "text/plain",
                        "size_bytes": 12,
                        "sha256_hash": "abc",
                        "state": FileState.ACTIVE,
                        "create_time": now,
                        "update_time": now,
                        "expiration_time": now + timedelta(hours=1),
                        "uri": "https://example.test/file",
                        "api_key": "key-a",
                        "upload_url": None,
                        "user_token": "user-token",
                        "upload_completed": now,
                    }
                ],
            )
        return source_engine


class TestStartupDatabaseConfig(DatabaseConfigTestBase):
    def test_async_pool_options_match_database_driver(self):
        self.assertEqual(build_async_pool_options("sqlite"), {})

        postgres_options = build_async_pool_options("postgresql")
        self.assertEqual(
            postgres_options,
            {
                "min_size": 5,
                "max_size": 20,
                "max_inactive_connection_lifetime": 1800,
            },
        )
        self.assertNotIn("pool_recycle", postgres_options)

        self.assertEqual(
            build_async_pool_options("mysql"),
            {"min_size": 5, "max_size": 20, "pool_recycle": 1800},
        )

    def test_startup_config_is_atomic_owner_only_and_round_trips(self):
        config_path = Path(self.temp_dir.name) / "data" / "database.json"
        payload = {
            "DATABASE_TYPE": "postgresql",
            "PGSQL_HOST": "postgres",
            "PGSQL_PORT": 5432,
            "PGSQL_USER": "gemini",
            "PGSQL_PASSWORD": "secret",
            "PGSQL_DATABASE": "gemini_balance",
        }

        save_database_config(payload, config_path)

        self.assertEqual(stat.S_IMODE(config_path.stat().st_mode), 0o600)
        self.assertEqual(load_database_config(config_path), payload)

    def test_startup_config_rejects_unknown_fields_and_invalid_type(self):
        config_path = Path(self.temp_dir.name) / "database.json"
        config_path.write_text(
            '{"DATABASE_TYPE": "sqlite", "UNKNOWN": true}',
            encoding="utf-8",
        )
        with self.assertRaises(RuntimeError):
            load_database_config(config_path)

        config_path.write_text(
            '{"DATABASE_TYPE": "oracle"}',
            encoding="utf-8",
        )
        with self.assertRaises(RuntimeError):
            load_database_config(config_path)

    def test_sqlite_path_must_stay_under_data(self):
        for invalid_path in ("", "/tmp/db.sqlite", "../db.sqlite", "nested/../../db"):
            with self.subTest(path=invalid_path):
                with self.assertRaises(ValidationError):
                    Settings(_env_file=None, SQLITE_DATABASE=invalid_path)


class TestDatabaseConfigService(DatabaseConfigTestBase):
    def test_normal_config_update_rejects_database_fields(self):
        with self.assertRaises(ValueError):
            asyncio.run(
                ConfigService.update_config({"DATABASE_TYPE": "postgresql"})
            )

    def test_blank_password_keeps_active_password_for_same_backend(self):
        with (
            patch.object(settings, "DATABASE_TYPE", "postgresql"),
            patch.object(settings, "PGSQL_HOST", "current-host"),
            patch.object(settings, "PGSQL_USER", "current-user"),
            patch.object(settings, "PGSQL_PASSWORD", "current-secret"),
            patch.object(settings, "PGSQL_DATABASE", "current-db"),
        ):
            target = DatabaseConfigService.resolve_target(
                {
                    "DATABASE_TYPE": "postgresql",
                    "PGSQL_HOST": "current-host",
                    "PGSQL_USER": "current-user",
                    "PGSQL_DATABASE": "current-db",
                    "PGSQL_PASSWORD": "",
                }
            )

        self.assertEqual(target.PGSQL_PASSWORD, "current-secret")

    def test_get_config_masks_both_database_passwords(self):
        missing_config = Path(self.temp_dir.name) / "missing.json"
        with (
            patch.object(settings, "API_KEYS", ["must-not-be-returned"]),
            patch.object(settings, "MYSQL_PASSWORD", "mysql-secret"),
            patch.object(settings, "PGSQL_PASSWORD", "pg-secret"),
            patch(
                "app.service.config.database_config_service.get_database_config_path",
                return_value=missing_config,
            ),
        ):
            result = DatabaseConfigService.get_config()

        self.assertEqual(result["MYSQL_PASSWORD"], "********")
        self.assertEqual(result["PGSQL_PASSWORD"], "********")
        self.assertTrue(result["MYSQL_PASSWORD_SET"])
        self.assertTrue(result["PGSQL_PASSWORD_SET"])
        self.assertNotIn("API_KEYS", result)

    def test_safe_error_removes_plain_and_url_encoded_passwords(self):
        config = Settings(
            _env_file=None,
            DATABASE_TYPE="postgresql",
            PGSQL_HOST="postgres",
            PGSQL_USER="gemini",
            PGSQL_PASSWORD="p@ss word",
            PGSQL_DATABASE="db",
        )

        message = _safe_error(
            RuntimeError("password=p@ss word encoded=p%40ss%20word"),
            config,
        )

        self.assertNotIn("p@ss word", message)
        self.assertNotIn("p%40ss%20word", message)
        self.assertIn("***", message)

    def test_save_config_wraps_connection_error_without_secret(self):
        payload = {
            "DATABASE_TYPE": "postgresql",
            "PGSQL_HOST": "postgres",
            "PGSQL_PORT": 5432,
            "PGSQL_USER": "gemini",
            "PGSQL_PASSWORD": "super-secret",
            "PGSQL_DATABASE": "db",
        }
        with patch.object(
            DatabaseConfigService,
            "_test_connection_sync",
            side_effect=RuntimeError("could not connect with super-secret"),
        ):
            with self.assertRaises(DatabaseMigrationError) as raised:
                DatabaseConfigService.save_config(payload)

        self.assertNotIn("super-secret", str(raised.exception))
        self.assertIn("数据库配置保存失败", str(raised.exception))

    def test_save_config_reports_unwritable_data_directory(self):
        payload = {
            "DATABASE_TYPE": "postgresql",
            "PGSQL_HOST": "postgres",
            "PGSQL_PORT": 5432,
            "PGSQL_USER": "gemini",
            "PGSQL_PASSWORD": "super-secret",
            "PGSQL_DATABASE": "db",
        }
        with (
            patch.object(DatabaseConfigService, "_test_connection_sync"),
            patch(
                "app.service.config.database_config_service.save_database_config",
                side_effect=PermissionError(13, "Permission denied"),
            ),
        ):
            with self.assertRaises(DatabaseMigrationError) as raised:
                DatabaseConfigService.save_config(payload)

        self.assertIn("/app/data", str(raised.exception))
        self.assertIn("10001:10001", str(raised.exception))

    def test_sqlite_migration_copies_types_and_filters_database_settings(self):
        source_engine = self.source_engine()
        target = Settings(
            _env_file=None,
            DATABASE_TYPE="sqlite",
            SQLITE_DATABASE="nested/target.db",
        )

        try:
            with patch(
                "app.service.config.database_config_service.engine",
                source_engine,
            ):
                copied = DatabaseConfigService._copy_database_sync(target)
        finally:
            source_engine.dispose()

        target_path = Path(self.temp_dir.name) / "data" / "nested" / "target.db"
        target_engine = create_engine(f"sqlite:///{target_path}")
        try:
            with target_engine.connect() as connection:
                settings_rows = connection.execute(
                    select(SettingsModel.__table__)
                ).mappings().all()
                error_row = connection.execute(
                    select(ErrorLog.__table__)
                ).mappings().one()
                file_row = connection.execute(
                    select(FileRecord.__table__)
                ).mappings().one()
                request_row = connection.execute(
                    select(RequestLog.__table__)
                ).mappings().one()
        finally:
            target_engine.dispose()

        self.assertEqual(copied["t_settings"], 1)
        self.assertEqual(copied["t_error_logs"], 1)
        self.assertEqual(copied["t_file_records"], 1)
        self.assertEqual(copied["t_request_log"], 1)
        self.assertEqual(settings_rows[0]["key"], "TIME_OUT")
        self.assertEqual(error_row["request_msg"], {"hello": "world"})
        self.assertEqual(file_row["state"], FileState.ACTIVE)
        self.assertEqual(request_row["latency_ms"], 12)

    def test_migration_rejects_non_empty_target(self):
        source_engine = self.source_engine()
        target = Settings(
            _env_file=None,
            DATABASE_TYPE="sqlite",
            SQLITE_DATABASE="non-empty.db",
        )
        target_path = Path(self.temp_dir.name) / "data" / "non-empty.db"
        target_engine = create_engine(f"sqlite:///{target_path}")
        Base.metadata.create_all(target_engine)

        try:
            with patch(
                "app.service.config.database_config_service.engine",
                source_engine,
            ):
                with self.assertRaises(DatabaseMigrationError):
                    DatabaseConfigService._copy_database_sync(target)
        finally:
            source_engine.dispose()
            target_engine.dispose()

    def test_save_failure_after_copy_drops_target_tables(self):
        target = Settings(
            _env_file=None,
            DATABASE_TYPE="sqlite",
            SQLITE_DATABASE="cleanup.db",
        )
        with (
            patch.object(
                DatabaseConfigService,
                "_copy_database_sync",
                return_value={"t_settings": 1},
            ),
            patch(
                "app.service.config.database_config_service.save_database_config",
                side_effect=OSError("write failed"),
            ),
            patch.object(
                DatabaseConfigService,
                "_drop_target_tables_sync",
            ) as drop_target,
        ):
            with self.assertRaises(DatabaseMigrationError):
                asyncio.run(
                    DatabaseConfigService.migrate(
                        {
                            "DATABASE_TYPE": "sqlite",
                            "SQLITE_DATABASE": "cleanup.db",
                        }
                    )
                )

        drop_target.assert_called_once_with(target)

    def test_postgresql_sequence_reset_is_skipped_for_sqlite(self):
        engine = create_engine("sqlite://")
        try:
            with engine.begin() as connection:
                DatabaseConfigService._reset_postgresql_sequences(
                    engine,
                    connection,
                )
        finally:
            engine.dispose()


if __name__ == "__main__":
    unittest.main()
