from datetime import datetime, timezone
from typing import Any, Dict, Optional

from app.config.config import settings
from app.log.logger import get_model_logger
from app.service.client.api_client import GeminiApiClient
from app.utils.model_helpers import split_model_name

logger = get_model_logger()


class ModelService:
    MODEL_CATEGORIES = (
        ("text", "文本输出模型"),
        ("multimodal", "多模态生成模型"),
        ("decisions", "Decisions API"),
        ("agent", "代理"),
        ("live", "Live API"),
        ("other", "其他模型"),
    )

    @staticmethod
    def _model_id(model: Dict[str, Any]) -> str:
        name = model.get("name", "")
        return name.split("/")[-1] if isinstance(name, str) else ""

    @classmethod
    def classify_model(cls, model: Dict[str, Any]) -> Dict[str, str]:
        """Classify a Gemini model using the metadata returned by the API."""
        name = cls._model_id(model).lower()
        searchable_fields = [
            name,
            str(model.get("baseModelId", "")),
            str(model.get("displayName", "")),
            str(model.get("description", "")),
        ]
        methods = {
            str(method).lower()
            for method in model.get("supportedGenerationMethods", [])
        }
        searchable = " ".join(searchable_fields).lower()

        if (
            "bidigeneratecontent" in methods
            or "live" in searchable
            or "transcribe" in searchable
        ):
            category = "live"
        elif any(
            token in searchable
            for token in ("deep-research", "deep_research", "antigravity", "agent")
        ):
            category = "agent"
        elif "decision" in searchable:
            category = "decisions"
        elif any(
            token in searchable
            for token in (
                "embedding",
                "embed-content",
                "embed_content",
                "computer-use",
                "computer_use",
                "robotics",
                "gemma",
            )
        ):
            category = "other"
        elif any(
            token in searchable
            for token in (
                "tts",
                "image",
                "imagen",
                "banana",
                "veo",
                "video",
                "audio",
                "speech",
                "lyria",
                "omni",
                "music",
            )
        ):
            category = "multimodal"
        elif "generatecontent" in methods or name.startswith("gemini"):
            category = "text"
        else:
            category = "other"

        labels = dict(cls.MODEL_CATEGORIES)
        return {"category": category, "category_label": labels[category]}

    @classmethod
    def _add_category(
        cls, model_data: Dict[str, Any], source_model: Dict[str, Any]
    ) -> None:
        model_data.update(cls.classify_model(source_model))

    @staticmethod
    def is_model_hidden(model_id: str) -> bool:
        """Return whether a model, its alias, or its base model is hidden."""
        if not isinstance(model_id, str):
            return False

        candidate = model_id.strip().split("/")[-1]
        if not candidate:
            return False

        hidden_models = {
            model.strip().split("/")[-1]
            for model in settings.HIDDEN_MODELS
            if isinstance(model, str) and model.strip()
        }
        if candidate in hidden_models:
            return True

        resolved_model, _ = split_model_name(candidate)
        return resolved_model in hidden_models

    @staticmethod
    def is_model_filtered(model_id: str) -> bool:
        """Return whether a legacy FILTERED_MODELS entry blocks the model."""
        if not isinstance(model_id, str):
            return False

        candidate = model_id.strip().split("/")[-1]
        if not candidate:
            return False

        filtered_models = {
            model.strip().split("/")[-1]
            for model in settings.FILTERED_MODELS
            if isinstance(model, str) and model.strip()
        }
        resolved_model, _ = split_model_name(candidate)
        return (
            candidate in filtered_models
            or resolved_model.split("/")[-1] in filtered_models
        )

    @staticmethod
    def _set_visibility_metadata(
        model_data: Dict[str, Any], model_id: str
    ) -> None:
        filtered_by_legacy_rule = ModelService.is_model_filtered(model_id)
        model_data["filtered_by_legacy_rule"] = filtered_by_legacy_rule
        model_data["enabled"] = not (
            ModelService.is_model_hidden(model_id)
            or filtered_by_legacy_rule
        )

    @staticmethod
    def _is_model_allowed(
        model_id: str,
        apply_free_tier_filter: bool = True,
        apply_hidden_filter: bool = True,
        apply_filtered_filter: bool = True,
    ) -> bool:
        if not model_id:
            return False
        candidate = model_id.strip().split("/")[-1]
        resolved_model, _ = split_model_name(candidate)
        resolved_model = resolved_model.split("/")[-1]
        if apply_filtered_filter and ModelService.is_model_filtered(model_id):
            return False
        if apply_hidden_filter and ModelService.is_model_hidden(model_id):
            return False
        if (
            not apply_free_tier_filter
            or not settings.FREE_TIER_MODEL_FILTER_ENABLED
        ):
            return True
        free_tier_models = {
            model.strip().split("/")[-1]
            for model in settings.FREE_TIER_MODELS
            if isinstance(model, str) and model.strip()
        }
        return resolved_model in free_tier_models

    async def get_gemini_models(
        self,
        api_key: str,
        base_url: Optional[str] = None,
        apply_free_tier_filter: bool = True,
        apply_hidden_filter: bool = True,
        apply_filtered_filter: bool = True,
    ) -> Optional[Dict[str, Any]]:
        api_client = GeminiApiClient(base_url=base_url or settings.BASE_URL)
        gemini_models = await api_client.get_models(api_key)

        if gemini_models is None:
            logger.error("从 API 客户端获取模型列表失败。")
            return None

        try:
            filtered_models_list = []
            for model in gemini_models.get("models", []):
                model_id = self._model_id(model)
                if self._is_model_allowed(
                    model_id,
                    apply_free_tier_filter,
                    apply_hidden_filter,
                    apply_filtered_filter,
                ):
                    filtered_models_list.append(model)
                else:
                    logger.debug(f"Filtered out unavailable model: {model_id}")

            gemini_models["models"] = filtered_models_list
            return gemini_models
        except Exception as e:
            logger.error(f"处理模型列表时出错: {e}")
            return None

    async def get_gemini_openai_models(
        self,
        api_key: str,
        base_url: Optional[str] = None,
        apply_free_tier_filter: bool = True,
        apply_hidden_filter: bool = True,
        apply_filtered_filter: bool = True,
        include_visibility_metadata: bool = False,
    ) -> Optional[Dict[str, Any]]:
        """获取 Gemini 模型并转换为 OpenAI 格式"""
        gemini_models = await self.get_gemini_models(
            api_key,
            base_url=base_url,
            apply_free_tier_filter=apply_free_tier_filter,
            apply_hidden_filter=apply_hidden_filter,
            apply_filtered_filter=apply_filtered_filter,
        )
        if gemini_models is None:
            return None

        return await self.convert_to_openai_models_format(
            gemini_models,
            apply_free_tier_filter=apply_free_tier_filter,
            apply_hidden_filter=apply_hidden_filter,
            apply_filtered_filter=apply_filtered_filter,
            include_visibility_metadata=include_visibility_metadata,
        )

    async def convert_to_openai_models_format(
        self,
        gemini_models: Dict[str, Any],
        apply_free_tier_filter: bool = True,
        apply_hidden_filter: bool = True,
        apply_filtered_filter: bool = True,
        include_visibility_metadata: bool = False,
    ) -> Dict[str, Any]:
        openai_format = {"object": "list", "data": [], "success": True}
        created = int(datetime.now(timezone.utc).timestamp())

        for model in gemini_models.get("models", []):
            model_id = self._model_id(model)
            if not self._is_model_allowed(
                model_id,
                apply_free_tier_filter,
                apply_hidden_filter,
                apply_filtered_filter,
            ):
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
            if include_visibility_metadata:
                self._set_visibility_metadata(openai_model, model_id)
                openai_model["is_derived"] = False
                self._add_category(openai_model, model)
            openai_format["data"].append(openai_model)

            if model_id in settings.SEARCH_MODELS:
                search_model = openai_model.copy()
                search_model["id"] = f"{model_id}-search"
                if include_visibility_metadata:
                    self._set_visibility_metadata(
                        search_model, search_model["id"]
                    )
                    search_model["is_derived"] = True
                    self._add_category(
                        search_model,
                        {**model, "name": f"models/{search_model['id']}"},
                    )
                if include_visibility_metadata or not self.is_model_hidden(
                    search_model["id"]
                ):
                    openai_format["data"].append(search_model)
            if model_id in settings.IMAGE_MODELS:
                image_model = openai_model.copy()
                image_model["id"] = f"{model_id}-image"
                if include_visibility_metadata:
                    self._set_visibility_metadata(
                        image_model, image_model["id"]
                    )
                    image_model["is_derived"] = True
                    self._add_category(
                        image_model,
                        {**model, "name": f"models/{image_model['id']}"},
                    )
                if include_visibility_metadata or not self.is_model_hidden(
                    image_model["id"]
                ):
                    openai_format["data"].append(image_model)
            if model_id in settings.THINKING_MODELS:
                non_thinking_model = openai_model.copy()
                non_thinking_model["id"] = f"{model_id}-non-thinking"
                if include_visibility_metadata:
                    self._set_visibility_metadata(
                        non_thinking_model, non_thinking_model["id"]
                    )
                    non_thinking_model["is_derived"] = True
                    self._add_category(
                        non_thinking_model,
                        {
                            **model,
                            "name": f"models/{non_thinking_model['id']}",
                        },
                    )
                if include_visibility_metadata or not self.is_model_hidden(
                    non_thinking_model["id"]
                ):
                    openai_format["data"].append(non_thinking_model)

        if settings.CREATE_IMAGE_MODEL and self._is_model_allowed(
            settings.CREATE_IMAGE_MODEL,
            apply_free_tier_filter,
            apply_hidden_filter,
            apply_filtered_filter,
        ):
            image_chat_model = {
                "id": f"{settings.CREATE_IMAGE_MODEL}-chat",
                "object": "model",
                "created": created,
                "owned_by": "google",
                "permission": [],
                "root": f"models/{settings.CREATE_IMAGE_MODEL}",
                "parent": None,
            }
            if include_visibility_metadata:
                self._set_visibility_metadata(
                    image_chat_model, image_chat_model["id"]
                )
                image_chat_model["is_derived"] = True
                self._add_category(
                    image_chat_model,
                    {
                        "name": f"models/{image_chat_model['id']}",
                        "description": "Image generation chat model",
                    },
                )
            if include_visibility_metadata or not self.is_model_hidden(
                image_chat_model["id"]
            ):
                openai_format["data"].append(image_chat_model)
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
                True,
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
        if not self._is_model_allowed(
            resolved_model, apply_free_tier_filter, True
        ) or self.is_model_hidden(model):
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
        if "chat" in suffixes and resolved_model != settings.CREATE_IMAGE_MODEL:
            return False
        return bool(resolved_model)
