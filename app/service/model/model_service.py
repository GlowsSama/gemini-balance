from datetime import datetime, timezone
from typing import Any, Dict, Optional

from app.config.config import settings
from app.log.logger import get_model_logger
from app.service.client.api_client import GeminiApiClient
from app.utils.model_helpers import split_model_name

logger = get_model_logger()


class ModelService:
    @staticmethod
    def _model_id(model: Dict[str, Any]) -> str:
        name = model.get("name", "")
        return name.split("/")[-1] if isinstance(name, str) else ""

    @staticmethod
    def _is_model_allowed(
        model_id: str, apply_free_tier_filter: bool = True
    ) -> bool:
        if not model_id or model_id in settings.FILTERED_MODELS:
            return False
        if (
            not apply_free_tier_filter
            or not settings.FREE_TIER_MODEL_FILTER_ENABLED
        ):
            return True
        return model_id in settings.FREE_TIER_MODELS

    async def get_gemini_models(
        self,
        api_key: str,
        base_url: str = settings.BASE_URL,
        apply_free_tier_filter: bool = True,
    ) -> Optional[Dict[str, Any]]:
        api_client = GeminiApiClient(base_url=base_url)
        gemini_models = await api_client.get_models(api_key)

        if gemini_models is None:
            logger.error("从 API 客户端获取模型列表失败。")
            return None

        try:
            filtered_models_list = []
            for model in gemini_models.get("models", []):
                model_id = self._model_id(model)
                if self._is_model_allowed(model_id, apply_free_tier_filter):
                    filtered_models_list.append(model)
                else:
                    logger.debug(f"Filtered out unavailable model: {model_id}")

            gemini_models["models"] = filtered_models_list
            return gemini_models
        except Exception as e:
            logger.error(f"处理模型列表时出错: {e}")
            return None

    async def get_gemini_openai_models(
        self, api_key: str, apply_free_tier_filter: bool = True
    ) -> Optional[Dict[str, Any]]:
        """获取 Gemini 模型并转换为 OpenAI 格式"""
        gemini_models = await self.get_gemini_models(
            api_key, apply_free_tier_filter=apply_free_tier_filter
        )
        if gemini_models is None:
            return None

        return await self.convert_to_openai_models_format(
            gemini_models, apply_free_tier_filter=apply_free_tier_filter
        )

    async def convert_to_openai_models_format(
        self,
        gemini_models: Dict[str, Any],
        apply_free_tier_filter: bool = True,
    ) -> Dict[str, Any]:
        openai_format = {"object": "list", "data": [], "success": True}
        created = int(datetime.now(timezone.utc).timestamp())

        for model in gemini_models.get("models", []):
            model_id = self._model_id(model)
            if not self._is_model_allowed(model_id, apply_free_tier_filter):
                continue
            openai_model = {
                "id": model_id,
                "object": "model",
                "created": created,
                "owned_by": "google",
                "permission": [],
                "root": model["name"],
                "parent": None,
            }
            openai_format["data"].append(openai_model)

            if model_id in settings.SEARCH_MODELS:
                search_model = openai_model.copy()
                search_model["id"] = f"{model_id}-search"
                openai_format["data"].append(search_model)
            if model_id in settings.IMAGE_MODELS:
                image_model = openai_model.copy()
                image_model["id"] = f"{model_id}-image"
                openai_format["data"].append(image_model)
            if model_id in settings.THINKING_MODELS:
                non_thinking_model = openai_model.copy()
                non_thinking_model["id"] = f"{model_id}-non-thinking"
                openai_format["data"].append(non_thinking_model)

        if settings.CREATE_IMAGE_MODEL and self._is_model_allowed(
            settings.CREATE_IMAGE_MODEL, apply_free_tier_filter
        ):
            openai_format["data"].append(
                {
                    "id": f"{settings.CREATE_IMAGE_MODEL}-chat",
                    "object": "model",
                    "created": created,
                    "owned_by": "google",
                    "permission": [],
                    "root": f"models/{settings.CREATE_IMAGE_MODEL}",
                    "parent": None,
                }
            )
        return openai_format

    def filter_openai_models(
        self,
        openai_models: Dict[str, Any],
        apply_free_tier_filter: bool = True,
    ) -> Dict[str, Any]:
        filtered = dict(openai_models)
        filtered["data"] = [
            model
            for model in openai_models.get("data", [])
            if self._is_model_allowed(
                self._model_id({"name": model.get("id", "")}),
                apply_free_tier_filter,
            )
        ]
        return filtered

    async def check_model_support(
        self, model: str, apply_free_tier_filter: bool = True
    ) -> bool:
        if not model or not isinstance(model, str):
            return False

        model = model.strip()
        resolved_model, suffixes = split_model_name(model)
        resolved_model = resolved_model.split("/")[-1]
        if not self._is_model_allowed(resolved_model, apply_free_tier_filter):
            return False
        if "search" in suffixes and resolved_model not in settings.SEARCH_MODELS:
            return False
        if "image" in suffixes and resolved_model not in settings.IMAGE_MODELS:
            return False
        if (
            "non-thinking" in suffixes
            and resolved_model not in settings.THINKING_MODELS
        ):
            return False
        return bool(resolved_model)
