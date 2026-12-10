"""
应用程序配置模块
"""

import datetime
import json
from pathlib import Path
from types import UnionType
from typing import Any, Dict, List, Optional, Type, get_args, get_origin
from typing import Union

from pydantic import (
    Field,
    ValidationError,
    ValidationInfo,
    field_validator,
    model_validator,
)
from pydantic_settings import BaseSettings
from sqlalchemy import insert, select, update

from app.core.constants import (
    API_VERSION,
    DEFAULT_CREATE_IMAGE_MODEL,
    DEFAULT_FILTER_MODELS,
    DEFAULT_FREE_TIER_MODELS,
    DEFAULT_MODEL,
    DEFAULT_SAFETY_SETTINGS,
    DEFAULT_STREAM_CHUNK_SIZE,
    DEFAULT_STREAM_LONG_TEXT_THRESHOLD,
    DEFAULT_STREAM_MAX_DELAY,
    DEFAULT_STREAM_MIN_DELAY,
    DEFAULT_STREAM_SHORT_TEXT_THRESHOLD,
    DEFAULT_TIMEOUT,
    MAX_RETRIES,
)
from app.log.logger import Logger
from app.database.datetime_utils import utc_now_naive
from app.database.startup_config import (
    DATABASE_SETTING_FIELDS,
    load_database_config,
)

KEY_ROUTING_STRATEGIES = {
    "load_balance",
    "weighted",
    "single_key_exhausted",
}
KEY_ROUTING_STRATEGY_ALIASES = {
    "round_robin": "load_balance",
    "round-robin": "load_balance",
    "load-balance": "load_balance",
    "weighted_average": "weighted",
    "weighted-average": "weighted",
    "single_key": "single_key_exhausted",
    "single-key": "single_key_exhausted",
    "single-key-exhausted": "single_key_exhausted",
    "sticky": "single_key_exhausted",
}


def normalize_hidden_models(values: Any) -> List[str]:
    """Normalize model IDs stored in HIDDEN_MODELS."""
    if values is None:
        return []
    if isinstance(values, str):
        raw_values = values.strip()
        if not raw_values:
            return []
        try:
            decoded = json.loads(raw_values)
            values = decoded if isinstance(decoded, list) else [raw_values]
        except json.JSONDecodeError:
            values = raw_values.split(",")
    if not isinstance(values, (list, tuple, set)):
        return []

    normalized: List[str] = []
    seen: set[str] = set()
    for value in values:
        if not isinstance(value, str):
            continue
        model_id = value.strip()
        if model_id.startswith("models/"):
            model_id = model_id.removeprefix("models/")
        if model_id and model_id not in seen:
            normalized.append(model_id)
            seen.add(model_id)
    return normalized


def normalize_key_routing_strategy(value: Any) -> str:
    """Normalize key routing strategy names and compatibility aliases."""
    if value is None:
        return "load_balance"
    strategy = str(value).strip().lower()
    if not strategy:
        return "load_balance"
    strategy = KEY_ROUTING_STRATEGY_ALIASES.get(strategy, strategy)
    if strategy not in KEY_ROUTING_STRATEGIES:
        allowed = ", ".join(sorted(KEY_ROUTING_STRATEGIES))
        raise ValueError(f"KEY_ROUTING_STRATEGY must be one of: {allowed}")
    return strategy


def normalize_api_key_weights(values: Any) -> Dict[str, int]:
    """Normalize per-key weights, defaulting missing keys to weight 1 later."""
    if values is None or values == "":
        return {}
    if isinstance(values, str):
        try:
            values = json.loads(values)
        except json.JSONDecodeError as exc:
            raise ValueError("API_KEY_WEIGHTS must be a JSON object") from exc
    if not isinstance(values, dict):
        raise ValueError("API_KEY_WEIGHTS must be a JSON object")

    normalized: Dict[str, int] = {}
    for key, weight in values.items():
        if not isinstance(key, str) or not key.strip():
            continue
        try:
            parsed_weight = int(weight)
        except (TypeError, ValueError) as exc:
            raise ValueError(f"Invalid API key weight: {weight!r}") from exc
        if not 1 <= parsed_weight <= 1000:
            raise ValueError("API key weights must be between 1 and 1000")
        normalized[key.strip()] = parsed_weight
    return normalized


class Settings(BaseSettings):
    # 数据库配置
    DATABASE_TYPE: str = "sqlite"  # sqlite, mysql 或 postgresql
    SQLITE_DATABASE: str = "default_db"
    MYSQL_HOST: str = ""
    MYSQL_PORT: int = 3306
    MYSQL_USER: str = ""
    MYSQL_PASSWORD: str = ""
    MYSQL_DATABASE: str = ""
    MYSQL_SOCKET: str = ""
    PGSQL_HOST: str = ""
    PGSQL_PORT: int = Field(default=5432, ge=1, le=65535)
    PGSQL_USER: str = ""
    PGSQL_PASSWORD: str = ""
    PGSQL_DATABASE: str = ""
    PGSQL_SSL_MODE: str = ""

    @field_validator("DATABASE_TYPE")
    def validate_database_type(cls, v: str) -> str:
        normalized = v.strip().lower()
        if normalized not in {"sqlite", "mysql", "postgresql"}:
            raise ValueError(
                "DATABASE_TYPE must be one of 'sqlite', 'mysql', or 'postgresql'"
            )
        return normalized

    @field_validator("SQLITE_DATABASE")
    def validate_sqlite_database(cls, v: str) -> str:
        """Keep SQLite files under the application's data directory."""
        normalized = str(v).strip()
        if not normalized:
            raise ValueError("SQLITE_DATABASE must not be empty")

        database_path = Path(normalized)
        if database_path.is_absolute() or ".." in database_path.parts:
            raise ValueError(
                "SQLITE_DATABASE must be a relative path without '..'"
            )
        return normalized

    # 验证 MySQL 配置
    @field_validator(
        "MYSQL_HOST", "MYSQL_PORT", "MYSQL_USER", "MYSQL_PASSWORD", "MYSQL_DATABASE"
    )
    def validate_mysql_config(cls, v: Any, info: ValidationInfo) -> Any:
        if info.data.get("DATABASE_TYPE") == "mysql":
            if v is None or v == "":
                raise ValueError(
                    "MySQL configuration is required when DATABASE_TYPE is 'mysql'"
                )
        return v

    # 验证 PostgreSQL 配置
    @field_validator(
        "PGSQL_HOST",
        "PGSQL_PORT",
        "PGSQL_USER",
        "PGSQL_PASSWORD",
        "PGSQL_DATABASE",
    )
    def validate_postgresql_config(cls, v: Any, info: ValidationInfo) -> Any:
        if info.data.get("DATABASE_TYPE") == "postgresql":
            if v is None or v == "":
                raise ValueError(
                    "PostgreSQL configuration is required when "
                    "DATABASE_TYPE is 'postgresql'"
                )
        return v

    @field_validator("PGSQL_SSL_MODE")
    def validate_postgresql_ssl_mode(cls, v: str) -> str:
        normalized = v.strip().lower()
        allowed_modes = {
            "",
            "disable",
            "allow",
            "prefer",
            "require",
            "verify-ca",
            "verify-full",
        }
        if normalized not in allowed_modes:
            raise ValueError(
                "PGSQL_SSL_MODE must be one of: disable, allow, prefer, "
                "require, verify-ca, verify-full"
            )
        return normalized

    # API相关配置
    API_KEYS: List[str] = []
    ALLOWED_TOKENS: List[str] = []
    BASE_URL: str = f"https://generativelanguage.googleapis.com/{API_VERSION}"
    AUTH_TOKEN: str = ""
    MAX_FAILURES: int = Field(default=3, ge=1, le=100)
    KEY_COOLDOWN_SECONDS: int = Field(default=60, ge=0, le=86400)
    KEY_SERVER_ERROR_COOLDOWN_SECONDS: int = Field(default=5, ge=0, le=3600)
    KEY_ROUTING_STRATEGY: str = "load_balance"
    API_KEY_WEIGHTS: Dict[str, int] = {}
    TEST_MODEL: str = DEFAULT_MODEL
    TIME_OUT: int = Field(default=DEFAULT_TIMEOUT, ge=1, le=600)
    MAX_RETRIES: int = Field(default=MAX_RETRIES, ge=1, le=10)
    PROXIES: List[str] = []
    PROXIES_USE_CONSISTENCY_HASH_BY_API_KEY: bool = True  # 是否使用一致性哈希来选择代理
    VERTEX_API_KEYS: List[str] = []
    VERTEX_EXPRESS_BASE_URL: str = (
        "https://aiplatform.googleapis.com/v1beta1/publishers/google"
    )

    # 智能路由配置
    URL_NORMALIZATION_ENABLED: bool = False  # 是否启用智能路由映射功能

    # 自定义 Headers
    CUSTOM_HEADERS: Dict[str, str] = {}

    # 模型相关配置
    SEARCH_MODELS: List[str] = ["gemini-2.5-flash", "gemini-2.5-pro"]
    IMAGE_MODELS: List[str] = ["gemini-2.0-flash-exp", "gemini-2.5-flash-image-preview"]
    FILTERED_MODELS: List[str] = DEFAULT_FILTER_MODELS
    HIDDEN_MODELS: List[str] = []
    FREE_TIER_MODEL_FILTER_ENABLED: bool = False
    FREE_TIER_MODELS: List[str] = DEFAULT_FREE_TIER_MODELS
    TOOLS_CODE_EXECUTION_ENABLED: bool = False
    # 是否启用网址上下文
    URL_CONTEXT_ENABLED: bool = False
    URL_CONTEXT_MODELS: List[str] = [
        "gemini-2.5-pro",
        "gemini-2.5-flash",
        "gemini-2.5-flash-lite",
        "gemini-2.0-flash",
        "gemini-2.0-flash-live-001",
    ]
    SHOW_SEARCH_LINK: bool = True
    SHOW_THINKING_PROCESS: bool = True
    THINKING_MODELS: List[str] = []
    THINKING_BUDGET_MAP: Dict[str, float] = {}
    MODEL_ALIASES: Dict[str, str] = {}

    # TTS相关配置
    TTS_MODEL: str = "gemini-2.5-flash-preview-tts"
    TTS_VOICE_NAME: str = "Zephyr"
    TTS_SPEED: str = "normal"

    # 图像生成相关配置
    PAID_KEY: str = ""
    CREATE_IMAGE_MODEL: str = DEFAULT_CREATE_IMAGE_MODEL
    UPLOAD_PROVIDER: str = "smms"
    SMMS_SECRET_TOKEN: str = ""
    PICGO_API_KEY: str = ""
    PICGO_API_URL: str = "https://www.picgo.net/api/1/upload"
    CLOUDFLARE_IMGBED_URL: str = ""
    CLOUDFLARE_IMGBED_AUTH_CODE: str = ""
    CLOUDFLARE_IMGBED_UPLOAD_FOLDER: str = ""
    # 阿里云OSS配置
    OSS_ENDPOINT: str = ""
    # Deprecated compatibility field: accepted from existing .env files but unused.
    OSS_ENDPOINT_INNER: str = ""
    OSS_ACCESS_KEY: str = ""
    OSS_ACCESS_KEY_SECRET: str = ""
    OSS_BUCKET_NAME: str = ""
    OSS_REGION: str = ""

    # 流式输出优化器配置
    STREAM_OPTIMIZER_ENABLED: bool = False
    STREAM_MIN_DELAY: float = Field(default=DEFAULT_STREAM_MIN_DELAY, ge=0, le=1)
    STREAM_MAX_DELAY: float = Field(default=DEFAULT_STREAM_MAX_DELAY, ge=0, le=1)
    STREAM_SHORT_TEXT_THRESHOLD: int = Field(
        default=DEFAULT_STREAM_SHORT_TEXT_THRESHOLD, ge=1, le=100
    )
    STREAM_LONG_TEXT_THRESHOLD: int = Field(
        default=DEFAULT_STREAM_LONG_TEXT_THRESHOLD, ge=1, le=1000
    )
    STREAM_CHUNK_SIZE: int = Field(
        default=DEFAULT_STREAM_CHUNK_SIZE, ge=1, le=100
    )

    # 假流式配置 (Fake Streaming Configuration)
    FAKE_STREAM_ENABLED: bool = False  # 是否启用假流式输出
    FAKE_STREAM_EMPTY_DATA_INTERVAL_SECONDS: int = Field(
        default=5, ge=1, le=60
    )  # 假流式发送空数据的间隔时间（秒）

    # 调度器配置
    CHECK_INTERVAL_HOURS: int = Field(default=1, ge=0, le=168)  # 默认检查间隔为1小时
    TIMEZONE: str = "Asia/Shanghai"  # 默认时区

    # github
    GITHUB_REPO_OWNER: str = "GlowsSama"
    GITHUB_REPO_NAME: str = "gemini-balance"

    # 日志配置
    LOG_LEVEL: str = "INFO"
    ERROR_LOG_RECORD_REQUEST_BODY: bool = False
    AUTO_DELETE_ERROR_LOGS_ENABLED: bool = True
    AUTO_DELETE_ERROR_LOGS_DAYS: int = Field(default=7, ge=1, le=3650)
    AUTO_DELETE_REQUEST_LOGS_ENABLED: bool = False
    AUTO_DELETE_REQUEST_LOGS_DAYS: int = Field(default=30, ge=1, le=3650)
    SAFETY_SETTINGS: List[Dict[str, str]] = DEFAULT_SAFETY_SETTINGS

    # Files API
    FILES_CLEANUP_ENABLED: bool = True
    FILES_CLEANUP_INTERVAL_HOURS: int = Field(default=1, ge=1, le=168)
    FILES_USER_ISOLATION_ENABLED: bool = True

    # Admin Session Configuration
    ADMIN_SESSION_EXPIRE: int = Field(
        default=3600,
        ge=300,
        le=86400,
        description="Admin session expiration time in seconds (5 minutes to 24 hours)",
    )
    ADMIN_COOKIE_SECURE: Optional[bool] = None
    CORS_ALLOW_ORIGINS: List[str] = []

    @field_validator("HIDDEN_MODELS", mode="before")
    def validate_hidden_models(cls, v: Any) -> List[str]:
        return normalize_hidden_models(v)

    @field_validator("KEY_ROUTING_STRATEGY", mode="before")
    def validate_key_routing_strategy(cls, v: Any) -> str:
        return normalize_key_routing_strategy(v)

    @field_validator("API_KEY_WEIGHTS", mode="before")
    def validate_api_key_weights(cls, v: Any) -> Dict[str, int]:
        return normalize_api_key_weights(v)

    @model_validator(mode="after")
    def validate_stream_ranges(self):
        """Reject stream settings that would make interpolation invalid."""
        if self.STREAM_MAX_DELAY < self.STREAM_MIN_DELAY:
            raise ValueError(
                "STREAM_MAX_DELAY must be greater than or equal to STREAM_MIN_DELAY"
            )
        if self.STREAM_LONG_TEXT_THRESHOLD <= self.STREAM_SHORT_TEXT_THRESHOLD:
            raise ValueError(
                "STREAM_LONG_TEXT_THRESHOLD must be greater than "
                "STREAM_SHORT_TEXT_THRESHOLD"
            )
        return self

    def __init__(self, **kwargs):
        super().__init__(**kwargs)
        # 设置默认AUTH_TOKEN（如果未提供）
        if not self.AUTH_TOKEN and self.ALLOWED_TOKENS:
            self.AUTH_TOKEN = self.ALLOWED_TOKENS[0]


# 创建全局配置实例。data/database.json 中由 WebUI 保存的选择优先于
# .env/环境变量，确保容器重启后仍使用用户选择的数据库。
settings = Settings(**load_database_config())


def _parse_db_value(key: str, db_value: str, target_type: Type) -> Any:
    """尝试将数据库字符串值解析为目标 Python 类型"""
    from app.log.logger import get_config_logger

    logger = get_config_logger()
    try:
        origin_type = get_origin(target_type)
        args = get_args(target_type)

        # Optional values are stored as text in the database. Resolve the
        # non-None branch before applying scalar/list/dict parsing.
        if origin_type in (Union, UnionType):
            non_none_args = [arg for arg in args if arg is not type(None)]
            if db_value == "" and len(non_none_args) < len(args):
                return None
            if len(non_none_args) == 1:
                return _parse_db_value(key, db_value, non_none_args[0])

        # 处理 List 类型
        if origin_type is list:
            # 处理 List[str]
            if args and args[0] == str:
                try:
                    parsed = json.loads(db_value)
                    if isinstance(parsed, list):
                        return [str(item) for item in parsed]
                except json.JSONDecodeError:
                    return [
                        item.strip() for item in db_value.split(",") if item.strip()
                    ]
                logger.warning(
                    f"Could not parse '{db_value}' as List[str] for key '{key}', falling back to comma split or empty list."
                )
                return [item.strip() for item in db_value.split(",") if item.strip()]
            # 处理 List[Dict[str, str]]
            elif args and get_origin(args[0]) is dict:
                try:
                    parsed = json.loads(db_value)
                    if isinstance(parsed, list):
                        valid = all(
                            isinstance(item, dict)
                            and all(isinstance(k, str) for k in item.keys())
                            and all(isinstance(v, str) for v in item.values())
                            for item in parsed
                        )
                        if valid:
                            return parsed
                        else:
                            logger.warning(
                                f"Invalid structure in List[Dict[str, str]] for key '{key}'. Value: {db_value}"
                            )
                            return []
                    else:
                        logger.warning(
                            f"Parsed DB value for key '{key}' is not a list type. Value: {db_value}"
                        )
                        return []
                except json.JSONDecodeError:
                    logger.error(
                        f"Could not parse '{db_value}' as JSON for List[Dict[str, str]] for key '{key}'. Returning empty list."
                    )
                    return []
                except Exception as e:
                    logger.error(
                        f"Error parsing List[Dict[str, str]] for key '{key}': {e}. Value: {db_value}. Returning empty list."
                    )
                    return []
        # 处理 Dict 类型
        elif origin_type is dict:
            # 处理 Dict[str, str]
            if args and args == (str, str):
                parsed_dict = {}
                try:
                    parsed = json.loads(db_value)
                    if isinstance(parsed, dict):
                        parsed_dict = {str(k): str(v) for k, v in parsed.items()}
                    else:
                        logger.warning(
                            f"Parsed DB value for key '{key}' is not a dictionary type. Value: {db_value}"
                        )
                except json.JSONDecodeError:
                    logger.error(
                        f"Could not parse '{db_value}' as Dict[str, str] for key '{key}'. Returning empty dict."
                    )
                return parsed_dict
            # 处理 Dict[str, int]
            elif args and args == (str, int):
                parsed_dict = {}
                try:
                    parsed = json.loads(db_value)
                    if isinstance(parsed, dict):
                        parsed_dict = {
                            str(k): int(v) for k, v in parsed.items()
                        }
                    else:
                        logger.warning(
                            f"Parsed DB value for key '{key}' is not a dictionary type. Value: {db_value}"
                        )
                except (json.JSONDecodeError, ValueError, TypeError) as e:
                    logger.error(
                        f"Could not parse '{db_value}' as Dict[str, int] for key '{key}': {e}. Returning empty dict."
                    )
                return parsed_dict
            # 处理 Dict[str, float]
            elif args and args == (str, float):
                parsed_dict = {}
                try:
                    parsed = json.loads(db_value)
                    if isinstance(parsed, dict):
                        parsed_dict = {str(k): float(v) for k, v in parsed.items()}
                    else:
                        logger.warning(
                            f"Parsed DB value for key '{key}' is not a dictionary type. Value: {db_value}"
                        )
                except (json.JSONDecodeError, ValueError, TypeError) as e1:
                    if isinstance(e1, json.JSONDecodeError) and "'" in db_value:
                        logger.warning(
                            f"Failed initial JSON parse for key '{key}'. Attempting to replace single quotes. Error: {e1}"
                        )
                        try:
                            corrected_db_value = db_value.replace("'", '"')
                            parsed = json.loads(corrected_db_value)
                            if isinstance(parsed, dict):
                                parsed_dict = {
                                    str(k): float(v) for k, v in parsed.items()
                                }
                            else:
                                logger.warning(
                                    f"Parsed DB value (after quote replacement) for key '{key}' is not a dictionary type. Value: {corrected_db_value}"
                                )
                        except (json.JSONDecodeError, ValueError, TypeError) as e2:
                            logger.error(
                                f"Could not parse '{db_value}' as Dict[str, float] for key '{key}' even after replacing quotes: {e2}. Returning empty dict."
                            )
                    else:
                        logger.error(
                            f"Could not parse '{db_value}' as Dict[str, float] for key '{key}': {e1}. Returning empty dict."
                        )
                return parsed_dict
        # 处理 bool
        elif target_type == bool:
            return db_value.lower() in ("true", "1", "yes", "on")
        # 处理 int
        elif target_type == int:
            return int(db_value)
        # 处理 float
        elif target_type == float:
            return float(db_value)
        # 默认为 str 或其他 pydantic 能直接处理的类型
        else:
            return db_value
    except (ValueError, TypeError, json.JSONDecodeError) as e:
        logger.warning(
            f"Failed to parse db_value '{db_value}' for key '{key}' as type {target_type}: {e}. Using original string value."
        )
        return db_value  # 解析失败则返回原始字符串


def _invalid_database_override_fields(
    error: ValidationError, override_fields: set[str]
) -> set[str]:
    """Map a validation error back to database override fields."""
    invalid_fields: set[str] = set()
    for detail in error.errors():
        location = detail.get("loc") or ()
        if location and isinstance(location[0], str):
            if location[0] in override_fields:
                invalid_fields.add(location[0])
            continue

        # Model-level validators do not expose field locations. Their messages
        # do include the affected field names, which lets us discard only the
        # database overrides that formed the invalid cross-field combination.
        message = str(detail.get("msg", ""))
        invalid_fields.update(
            field for field in override_fields if field in message
        )
    return invalid_fields


async def sync_initial_settings():
    """
    应用启动时同步配置：
    1. 从数据库加载设置。
    2. 将数据库设置合并到内存 settings (数据库优先)。
    3. 将最终的内存 settings 同步回数据库。
    """
    from app.log.logger import get_config_logger

    logger = get_config_logger()
    # 延迟导入以避免循环依赖和确保数据库连接已初始化
    from app.database.connection import database
    from app.database.models import Settings as SettingsModel

    global settings
    logger.info("Starting initial settings synchronization...")

    if not database.is_connected:
        try:
            await database.connect()
            logger.info("Database connection established for initial sync.")
        except Exception as e:
            logger.error(
                f"Failed to connect to database for initial settings sync: {e}. Skipping sync."
            )
            return

    try:
        # 1. 从数据库加载设置
        db_settings_raw: List[Dict[str, Any]] = []
        try:
            query = select(SettingsModel.key, SettingsModel.value)
            results = await database.fetch_all(query)
            db_settings_raw = [
                {"key": row["key"], "value": row["value"]} for row in results
            ]
            logger.info(f"Fetched {len(db_settings_raw)} settings from database.")
        except Exception as e:
            logger.error(
                f"Failed to fetch settings from database: {e}. Proceeding with environment/dotenv settings."
            )
            # 即使数据库读取失败，也要继续执行，确保基于 env/dotenv 的配置能同步到数据库

        db_settings_map: Dict[str, str] = {
            s["key"]: s["value"] for s in db_settings_raw
        }

        # 2. Parse all overrides first, then validate the complete combination
        # before touching the live settings object.
        candidate_config = settings.model_dump()
        database_override_fields: set[str] = set()

        for key, db_value in db_settings_map.items():
            if key in DATABASE_SETTING_FIELDS:
                logger.debug(
                    f"Skipping update of '{key}' in memory from database. "
                    "Database connection settings are controlled by the "
                    "startup database config or environment/dotenv."
                )
                continue

            field = Settings.model_fields.get(key)
            if field is None:
                logger.warning(
                    f"Database setting '{key}' not found in Settings model definition. Ignoring."
                )
                continue

            try:
                parsed_db_value = _parse_db_value(key, db_value, field.annotation)
                if parsed_db_value == getattr(settings, key):
                    continue
            except Exception as e:
                logger.error(
                    f"Error processing database setting for key '{key}': {e}"
                )
                continue

            candidate_config[key] = parsed_db_value
            database_override_fields.add(key)

        # If the merged result is invalid, discard only the database fields
        # identified by validation and retry. Other valid rows still load.
        rejected_fields: set[str] = set()
        candidate_settings = None
        while database_override_fields:
            try:
                candidate_settings = Settings(
                    _env_file=None,
                    **candidate_config,
                )
            except ValidationError as e:
                invalid_fields = _invalid_database_override_fields(
                    e, database_override_fields
                )
                if not invalid_fields:
                    logger.error(
                        "Database settings did not form a valid configuration "
                        f"and no individual override could be identified: {e}"
                    )
                    break

                rejected_fields.update(invalid_fields)
                for key in invalid_fields:
                    candidate_config[key] = getattr(settings, key)
                    database_override_fields.discard(key)
                logger.warning(
                    "Ignoring invalid database settings: "
                    + ", ".join(sorted(invalid_fields))
                )
            else:
                break

        if candidate_settings is not None:
            # Copy into the existing object so modules that imported `settings`
            # keep the same reference.
            settings.__dict__.update(candidate_settings.__dict__)
            logger.info(
                "Settings object updated after validating database values."
            )
        elif rejected_fields:
            logger.warning(
                "No database overrides were applied because they were invalid."
            )

        # 3. 将最终的内存 settings 同步回数据库
        final_memory_settings = settings.model_dump()
        settings_to_update: List[Dict[str, Any]] = []
        settings_to_insert: List[Dict[str, Any]] = []
        now = utc_now_naive()

        existing_db_keys = set(db_settings_map.keys())

        for key, value in final_memory_settings.items():
            if key in DATABASE_SETTING_FIELDS:
                logger.debug(
                    f"Skipping synchronization of '{key}' to database. "
                    "Database connection settings are controlled by the "
                    "startup database config or environment/dotenv."
                )
                continue

            # 序列化值为字符串或 JSON 字符串
            if isinstance(value, (list, dict)):
                db_value = json.dumps(value, ensure_ascii=False)
            elif isinstance(value, bool):
                db_value = str(value).lower()
            elif value is None:
                db_value = ""
            else:
                db_value = str(value)

            data = {
                "key": key,
                "value": db_value,
                "description": f"{key} configuration setting",
                "updated_at": now,
            }

            if key in existing_db_keys:
                # 仅当值与数据库中的不同时才更新
                if db_settings_map[key] != db_value:
                    settings_to_update.append(data)
            else:
                # 如果键不在数据库中，则插入
                data["created_at"] = now
                settings_to_insert.append(data)

        # 在事务中执行批量插入和更新
        if settings_to_insert or settings_to_update:
            try:
                async with database.transaction():
                    if settings_to_insert:
                        # 获取现有描述以避免覆盖
                        query_existing = select(
                            SettingsModel.key, SettingsModel.description
                        ).where(
                            SettingsModel.key.in_(
                                [s["key"] for s in settings_to_insert]
                            )
                        )
                        existing_desc = {
                            row["key"]: row["description"]
                            for row in await database.fetch_all(query_existing)
                        }
                        for item in settings_to_insert:
                            item["description"] = existing_desc.get(
                                item["key"], item["description"]
                            )

                        query_insert = insert(SettingsModel).values(settings_to_insert)
                        await database.execute(query=query_insert)
                        logger.info(
                            f"Synced (inserted) {len(settings_to_insert)} settings to database."
                        )

                    if settings_to_update:
                        # 获取现有描述以避免覆盖
                        query_existing = select(
                            SettingsModel.key, SettingsModel.description
                        ).where(
                            SettingsModel.key.in_(
                                [s["key"] for s in settings_to_update]
                            )
                        )
                        existing_desc = {
                            row["key"]: row["description"]
                            for row in await database.fetch_all(query_existing)
                        }

                        for setting_data in settings_to_update:
                            setting_data["description"] = existing_desc.get(
                                setting_data["key"], setting_data["description"]
                            )
                            query_update = (
                                update(SettingsModel)
                                .where(SettingsModel.key == setting_data["key"])
                                .values(
                                    value=setting_data["value"],
                                    description=setting_data["description"],
                                    updated_at=setting_data["updated_at"],
                                )
                            )
                            await database.execute(query=query_update)
                        logger.info(
                            f"Synced (updated) {len(settings_to_update)} settings to database."
                        )
            except Exception as e:
                logger.error(
                    f"Failed to sync settings to database during startup: {str(e)}"
                )
        else:
            logger.info(
                "No setting changes detected between memory and database during initial sync."
            )

        # 刷新日志等级
        Logger.update_log_levels(final_memory_settings.get("LOG_LEVEL"))

    except Exception as e:
        logger.error(f"An unexpected error occurred during initial settings sync: {e}")
    finally:
        if database.is_connected:
            try:
                pass
            except Exception as e:
                logger.error(f"Error disconnecting database after initial sync: {e}")

    logger.info("Initial settings synchronization finished.")
