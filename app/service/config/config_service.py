"""
配置服务模块
"""

import datetime
import json
from typing import Any, Dict, List

from fastapi import HTTPException
from sqlalchemy import insert, update

from app.config.config import Settings as ConfigSettings
from app.config.config import (
    normalize_api_key_weights,
    normalize_hidden_models,
    normalize_key_routing_strategy,
    settings,
)
from app.database.connection import database
from app.database.models import Settings
from app.database.services import get_all_settings
from app.database.startup_config import (
    DATABASE_SECRET_FIELDS,
    DATABASE_SETTING_FIELDS,
    MASKED_SECRET,
)
from app.log.logger import get_config_routes_logger
from app.service.key.key_manager import (
    get_key_manager_instance,
    reset_key_manager_instance,
)
from app.service.model.model_service import ModelService

logger = get_config_routes_logger()

KEY_MANAGER_SETTINGS = {
    "API_KEYS",
    "VERTEX_API_KEYS",
    "KEY_ROUTING_STRATEGY",
    "API_KEY_WEIGHTS",
    "MAX_FAILURES",
    "PAID_KEY",
}

SCHEDULER_SETTINGS = {
    "CHECK_INTERVAL_HOURS",
    "FILES_CLEANUP_ENABLED",
    "FILES_CLEANUP_INTERVAL_HOURS",
}


def _serialize_setting_value(value: Any) -> str:
    if isinstance(value, (list, dict)):
        return json.dumps(value, ensure_ascii=False)
    if isinstance(value, bool):
        return str(value).lower()
    if value is None:
        return ""
    return str(value)


class ConfigService:
    """配置服务类，用于管理应用程序配置"""

    @staticmethod
    async def get_config() -> Dict[str, Any]:
        config = settings.model_dump()
        for key in DATABASE_SECRET_FIELDS:
            if config.get(key):
                config[key] = MASKED_SECRET
        return config

    @staticmethod
    async def update_config(config_data: Dict[str, Any]) -> Dict[str, Any]:
        if not isinstance(config_data, dict):
            raise ValueError("Configuration payload must be a JSON object")

        known_fields = set(ConfigSettings.model_fields)
        unknown_fields = sorted(set(config_data) - known_fields)
        if unknown_fields:
            raise ValueError(
                "Unknown configuration fields: " + ", ".join(unknown_fields)
            )
        database_fields = sorted(set(config_data) & DATABASE_SETTING_FIELDS)
        if database_fields:
            raise ValueError(
                "Database connection settings must be changed from the "
                "database panel: " + ", ".join(database_fields)
            )

        normalized_config = dict(config_data)
        if "HIDDEN_MODELS" in normalized_config:
            normalized_config["HIDDEN_MODELS"] = normalize_hidden_models(
                normalized_config["HIDDEN_MODELS"]
            )
        if "KEY_ROUTING_STRATEGY" in normalized_config:
            normalized_config["KEY_ROUTING_STRATEGY"] = (
                normalize_key_routing_strategy(
                    normalized_config["KEY_ROUTING_STRATEGY"]
                )
            )
        if "API_KEY_WEIGHTS" in normalized_config:
            normalized_config["API_KEY_WEIGHTS"] = normalize_api_key_weights(
                normalized_config["API_KEY_WEIGHTS"]
            )

        candidate_settings = ConfigSettings(
            _env_file=None,
            **{
                **settings.model_dump(),
                **normalized_config,
            },
        )

        # 获取现有设置
        existing_settings_raw: List[Dict[str, Any]] = await get_all_settings()
        existing_settings_map: Dict[str, Dict[str, Any]] = {
            s["key"]: s for s in existing_settings_raw
        }
        existing_keys = set(existing_settings_map.keys())

        settings_to_update: List[Dict[str, Any]] = []
        settings_to_insert: List[Dict[str, Any]] = []
        now = datetime.datetime.now(datetime.timezone(datetime.timedelta(hours=8)))

        # 准备要更新或插入的数据
        for key in normalized_config:
            value = getattr(candidate_settings, key)
            db_value = _serialize_setting_value(value)

            # 仅当值发生变化时才更新
            if (
                key in existing_keys
                and str(existing_settings_map[key]["value"]) == db_value
            ):
                continue

            description = f"{key}配置项"

            data = {
                "key": key,
                "value": db_value,
                "description": description,
                "updated_at": now,
            }

            if key in existing_keys:
                data["description"] = existing_settings_map[key].get(
                    "description", description
                )
                settings_to_update.append(data)
            else:
                data["created_at"] = now
                settings_to_insert.append(data)

        # 在事务中执行批量插入和更新
        if settings_to_insert or settings_to_update:
            try:
                async with database.transaction():
                    if settings_to_insert:
                        query_insert = insert(Settings).values(settings_to_insert)
                        await database.execute(query=query_insert)
                        logger.info(
                            f"Bulk inserted {len(settings_to_insert)} settings."
                        )

                    if settings_to_update:
                        for setting_data in settings_to_update:
                            query_update = (
                                update(Settings)
                                .where(Settings.key == setting_data["key"])
                                .values(
                                    value=setting_data["value"],
                                    description=setting_data["description"],
                                    updated_at=setting_data["updated_at"],
                                )
                            )
                            await database.execute(query=query_update)
                        logger.info(f"Updated {len(settings_to_update)} settings.")
            except Exception as e:
                logger.error(f"Failed to bulk update/insert settings: {str(e)}")
                raise

        for key in normalized_config:
            setattr(settings, key, getattr(candidate_settings, key))
            logger.debug(f"Updated setting in memory: {key}")

        # 仅 KeyManager 依赖的配置变化时才重建实例，避免无关配置改动打乱轮询状态。
        if KEY_MANAGER_SETTINGS.intersection(normalized_config):
            await reset_key_manager_instance()
            await get_key_manager_instance(settings.API_KEYS, settings.VERTEX_API_KEYS)
            logger.info("KeyManager instance re-initialized with updated settings.")

        if SCHEDULER_SETTINGS.intersection(normalized_config):
            # Delayed import avoids coupling configuration persistence to app startup.
            from app.scheduler.scheduled_tasks import reload_scheduler_settings

            reload_scheduler_settings()

        return await ConfigService.get_config()

    @staticmethod
    async def delete_key(key_to_delete: str) -> Dict[str, Any]:
        """删除单个API密钥"""
        # 确保 settings.API_KEYS 是一个列表
        if not isinstance(settings.API_KEYS, list):
            settings.API_KEYS = []

        original_keys_count = len(settings.API_KEYS)
        # 创建一个不包含待删除密钥的新列表
        updated_api_keys = [k for k in settings.API_KEYS if k != key_to_delete]

        if len(updated_api_keys) < original_keys_count:
            await ConfigService.update_config({"API_KEYS": updated_api_keys})
            logger.info(f"密钥 '{key_to_delete}' 已成功删除。")
            return {"success": True, "message": f"密钥 '{key_to_delete}' 已成功删除。"}
        else:
            # 未找到密钥
            logger.warning(f"尝试删除密钥 '{key_to_delete}'，但未找到该密钥。")
            return {"success": False, "message": f"未找到密钥 '{key_to_delete}'。"}

    @staticmethod
    async def delete_selected_keys(keys_to_delete: List[str]) -> Dict[str, Any]:
        """批量删除选定的API密钥"""
        if not isinstance(settings.API_KEYS, list):
            settings.API_KEYS = []

        deleted_count = 0
        not_found_keys: List[str] = []

        current_api_keys = list(settings.API_KEYS)
        keys_actually_removed: List[str] = []

        for key_to_del in keys_to_delete:
            if key_to_del in current_api_keys:
                current_api_keys.remove(key_to_del)
                keys_actually_removed.append(key_to_del)
                deleted_count += 1
            else:
                not_found_keys.append(key_to_del)

        if deleted_count > 0:
            await ConfigService.update_config({"API_KEYS": current_api_keys})
            logger.info(
                f"成功删除 {deleted_count} 个密钥。密钥: {keys_actually_removed}"
            )
            message = f"成功删除 {deleted_count} 个密钥。"
            if not_found_keys:
                message += f" {len(not_found_keys)} 个密钥未找到: {not_found_keys}。"
            return {
                "success": True,
                "message": message,
                "deleted_count": deleted_count,
                "not_found_keys": not_found_keys,
            }
        else:
            message = "没有密钥被删除。"
            if not_found_keys:
                message = f"所有 {len(not_found_keys)} 个指定的密钥均未找到: {not_found_keys}。"
            elif not keys_to_delete:
                message = "未指定要删除的密钥。"
            logger.warning(message)
            return {
                "success": False,
                "message": message,
                "deleted_count": 0,
                "not_found_keys": not_found_keys,
            }

    @staticmethod
    async def reset_config() -> Dict[str, Any]:
        """
        将配置恢复为环境变量和 .env 提供的初始值，并持久化到数据库。

        数据库连接参数保持不变，避免当前进程写入错误数据库；这些参数
        即使修改，也需要重启后才会真正生效。

        Returns:
            Dict[str, Any]: 重置后的配置字典
        """
        environment_settings = _load_environment_settings()
        logger.info(
            "Resetting configuration to environment/.env values while preserving "
            "database connection settings outside the settings table."
        )
        reset_payload = environment_settings.model_dump()
        for key in DATABASE_SETTING_FIELDS:
            reset_payload.pop(key, None)
        return await ConfigService.update_config(reset_payload)

    @staticmethod
    async def fetch_ui_models() -> List[Dict[str, Any]]:
        """获取用于UI显示的模型列表"""
        try:
            key_manager = await get_key_manager_instance()
            model_service = ModelService()

            api_key = await key_manager.get_next_working_key()
            if not api_key:
                logger.error("No valid API keys available to fetch model list for UI.")
                raise HTTPException(
                    status_code=500,
                    detail="No valid API keys available to fetch model list.",
                )

            models = await model_service.get_gemini_openai_models(
                api_key,
                apply_free_tier_filter=False,
                apply_hidden_filter=False,
                apply_filtered_filter=False,
                include_visibility_metadata=True,
            )
            return models
        except HTTPException as e:
            raise e
        except Exception as e:
            logger.error(
                f"Failed to fetch models for UI in ConfigService: {e}", exc_info=True
            )
            raise HTTPException(
                status_code=500, detail=f"Failed to fetch models for UI: {str(e)}"
            )


def _load_environment_settings() -> ConfigSettings:
    """Load defaults from system environment and .env with env precedence."""
    return ConfigSettings(_env_file=".env")
