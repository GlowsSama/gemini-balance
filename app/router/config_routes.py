"""
配置路由模块
"""

import asyncio
from typing import Any, Dict, List

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, Field

from app.core.security import SecurityService
from app.log.logger import Logger, get_config_routes_logger
from app.service.config.config_service import ConfigService
from app.service.config.database_config_service import (
    DatabaseConfigPayload,
    DatabaseConfigService,
    DatabaseMigrationError,
)
from app.service.proxy.proxy_check_service import get_proxy_check_service, ProxyCheckResult
from app.utils.helpers import redact_key_for_logging

security_service = SecurityService()
router = APIRouter(
    prefix="/api/config",
    tags=["config"],
    dependencies=[Depends(security_service.verify_admin)],
)

logger = get_config_routes_logger()


@router.get("", response_model=Dict[str, Any])
async def get_config(request: Request):
    return await ConfigService.get_config()


@router.get("/database", response_model=Dict[str, Any])
async def get_database_config(request: Request):
    """Return the active deployment database configuration with masked secrets."""
    return DatabaseConfigService.get_config()


@router.post("/database/test", response_model=Dict[str, Any])
async def test_database_config(
    database_config: DatabaseConfigPayload, request: Request
):
    try:
        return await DatabaseConfigService.test_connection(database_config)
    except DatabaseMigrationError as e:
        raise HTTPException(status_code=400, detail=str(e))


@router.put("/database", response_model=Dict[str, Any])
async def save_database_config(
    database_config: DatabaseConfigPayload, request: Request
):
    try:
        return await asyncio.to_thread(
            DatabaseConfigService.save_config, database_config
        )
    except DatabaseMigrationError as e:
        raise HTTPException(status_code=400, detail=str(e))
    except Exception:
        logger.error("Failed to save database configuration")
        raise HTTPException(
            status_code=400,
            detail="数据库配置保存失败，请检查连接参数。",
        )


@router.post("/database/migrate", response_model=Dict[str, Any])
async def migrate_database_config(
    database_config: DatabaseConfigPayload, request: Request
):
    try:
        return await DatabaseConfigService.migrate(database_config)
    except DatabaseMigrationError as e:
        raise HTTPException(status_code=400, detail=str(e))
    except Exception:
        logger.error("Unexpected database migration failure")
        raise HTTPException(
            status_code=500,
            detail="数据库迁移失败，未切换当前连接。",
        )


@router.delete("/database/override", response_model=Dict[str, Any])
async def reset_database_config(request: Request):
    return DatabaseConfigService.reset_to_environment()


@router.put("", response_model=Dict[str, Any])
async def update_config(config_data: Dict[str, Any], request: Request):
    try:
        result = await ConfigService.update_config(config_data)
        if "LOG_LEVEL" in config_data:
            Logger.update_log_levels(result["LOG_LEVEL"])
            logger.info("Log levels updated after configuration change.")
        return result
    except Exception as e:
        logger.error(f"Error updating config or log levels: {e}", exc_info=True)
        raise HTTPException(status_code=400, detail=str(e))


@router.post("/reset", response_model=Dict[str, Any])
async def reset_config(request: Request):
    try:
        result = await ConfigService.reset_config()
        Logger.update_log_levels(result["LOG_LEVEL"])
        logger.info("Log levels updated after configuration reset.")
        return result
    except Exception as e:
        raise HTTPException(status_code=400, detail=str(e))


class DeleteKeysRequest(BaseModel):
    keys: List[str] = Field(..., description="List of API keys to delete")


@router.delete("/keys/{key_to_delete}", response_model=Dict[str, Any])
async def delete_single_key(key_to_delete: str, request: Request):
    try:
        logger.info(f"Attempting to delete key: {redact_key_for_logging(key_to_delete)}")
        result = await ConfigService.delete_key(key_to_delete)
        if not result.get("success"):
            raise HTTPException(
                status_code=(
                    404 if "not found" in result.get("message", "").lower() else 400
                ),
                detail=result.get("message"),
            )
        return result
    except HTTPException as e:
        raise e
    except Exception as e:
        logger.error(f"Error deleting key '{redact_key_for_logging(key_to_delete)}': {e}", exc_info=True)
        raise HTTPException(status_code=500, detail=f"Error deleting key: {str(e)}")


@router.post("/keys/delete-selected", response_model=Dict[str, Any])
async def delete_selected_keys_route(
    delete_request: DeleteKeysRequest, request: Request
):
    if not delete_request.keys:
        logger.warning("Attempt to bulk delete keys with an empty list.")
        raise HTTPException(status_code=400, detail="No keys provided for deletion.")

    try:
        logger.info(f"Attempting to bulk delete {len(delete_request.keys)} keys.")
        result = await ConfigService.delete_selected_keys(delete_request.keys)
        if not result.get("success") and result.get("deleted_count", 0) == 0:
            raise HTTPException(
                status_code=400, detail=result.get("message", "Failed to delete keys.")
            )
        return result
    except HTTPException as e:
        raise e
    except Exception as e:
        logger.error(f"Error bulk deleting keys: {e}", exc_info=True)
        raise HTTPException(
            status_code=500, detail=f"Error bulk deleting keys: {str(e)}"
        )


@router.get("/ui/models")
async def get_ui_models(request: Request):
    try:
        models = await ConfigService.fetch_ui_models()
        return models
    except HTTPException as e:
        raise e
    except Exception as e:
        logger.error(f"Unexpected error in /ui/models endpoint: {e}", exc_info=True)
        raise HTTPException(
            status_code=500,
            detail=f"An unexpected error occurred while fetching UI models: {str(e)}",
        )


class ProxyCheckRequest(BaseModel):
    """Proxy check request"""
    proxy: str = Field(..., description="Proxy address to check")
    use_cache: bool = Field(True, description="Whether to use cached results")


class ProxyBatchCheckRequest(BaseModel):
    """Batch proxy check request"""
    proxies: List[str] = Field(..., description="List of proxy addresses to check")
    use_cache: bool = Field(True, description="Whether to use cached results")
    max_concurrent: int = Field(5, description="Maximum concurrent check count", ge=1, le=10)


@router.post("/proxy/check", response_model=ProxyCheckResult)
async def check_single_proxy(proxy_request: ProxyCheckRequest, request: Request):
    """Check if a single proxy is available"""
    try:
        logger.info(f"Checking single proxy: {proxy_request.proxy}")
        proxy_service = get_proxy_check_service()
        result = await proxy_service.check_single_proxy(
            proxy_request.proxy, 
            proxy_request.use_cache
        )
        return result
    except Exception as e:
        logger.error(f"Proxy check failed: {str(e)}", exc_info=True)
        raise HTTPException(status_code=500, detail=f"Proxy check failed: {str(e)}")


@router.post("/proxy/check-all", response_model=List[ProxyCheckResult])
async def check_all_proxies(batch_request: ProxyBatchCheckRequest, request: Request):
    """Check multiple proxies availability"""
    try:
        logger.info(f"Batch checking {len(batch_request.proxies)} proxies")
        proxy_service = get_proxy_check_service()
        results = await proxy_service.check_multiple_proxies(
            batch_request.proxies,
            batch_request.use_cache,
            batch_request.max_concurrent
        )
        return results
    except Exception as e:
        logger.error(f"Batch proxy check failed: {str(e)}", exc_info=True)
        raise HTTPException(status_code=500, detail=f"Batch proxy check failed: {str(e)}")


@router.get("/proxy/cache-stats")
async def get_proxy_cache_stats(request: Request):
    """Get proxy check cache statistics"""
    try:
        proxy_service = get_proxy_check_service()
        stats = proxy_service.get_cache_stats()
        return stats
    except Exception as e:
        logger.error(f"Get proxy cache stats failed: {str(e)}", exc_info=True)
        raise HTTPException(status_code=500, detail=f"Get cache stats failed: {str(e)}")


@router.post("/proxy/clear-cache")
async def clear_proxy_cache(request: Request):
    """Clear proxy check cache"""
    try:
        proxy_service = get_proxy_check_service()
        proxy_service.clear_cache()
        return {"success": True, "message": "Proxy check cache cleared"}
    except Exception as e:
        logger.error(f"Clear proxy cache failed: {str(e)}", exc_info=True)
        raise HTTPException(status_code=500, detail=f"Clear cache failed: {str(e)}")
