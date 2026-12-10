import asyncio
import json
import time
import unittest
from types import SimpleNamespace
from typing import Optional
from unittest.mock import AsyncMock, patch

from fastapi import FastAPI, HTTPException
from fastapi.testclient import TestClient
from pydantic import ValidationError

from app.config.config import (
    Settings,
    _parse_db_value,
    normalize_api_key_weights,
    normalize_hidden_models,
    normalize_key_routing_strategy,
    settings,
)
from app.core.application import create_app
from app.database.urls import build_postgresql_urls
from app.domain.gemini_models import GeminiContent, GeminiRequest, VerifySelectedKeysRequest
from app.domain.openai_models import ChatRequest, ResponsesRequest
from app.exception.upstream import UpstreamApiError, get_error_details
from app.handler.message_converter import OpenAIMessageConverter
from app.handler.response_handler import OpenAIResponseHandler
from app.handler.retry_handler import RetryHandler
from app.router import config_routes, gemini_routes
from app.router.gemini_routes import verify_selected_keys
from app.service.chat.gemini_chat_service import (
    GeminiChatService,
    _build_payload,
    _build_tools as build_gemini_tools,
)
from app.service.chat.openai_chat_service import (
    _build_payload as build_openai_payload,
    _build_tool_config,
    _build_tools as build_openai_tools,
)
from app.service.chat.responses_adapter import (
    chat_completion_to_response,
    responses_to_chat_request,
    stream_chat_to_response_events,
)
from app.service.chat.vertex_express_chat_service import (
    _build_tools as build_vertex_tools,
)
from app.service.config.config_service import ConfigService
from app.service.key.key_manager import KeyManager
from app.service.model.model_service import ModelService
from app.utils.gemini_schema import clean_gemini_json_schema
from app.utils.model_helpers import resolve_model_name
from app.utils.thought_signature_store import clear_thought_signatures


class TestUpstreamErrors(unittest.TestCase):
    def test_error_classification_and_retry_after(self):
        self.assertTrue(UpstreamApiError(429, "rate limited").retryable)
        self.assertTrue(UpstreamApiError(503, "unavailable").retryable)
        self.assertTrue(UpstreamApiError(0, "network").retryable)
        self.assertFalse(UpstreamApiError(400, "bad request").retryable)
        self.assertFalse(UpstreamApiError(404, "missing").retryable)
        self.assertEqual(
            UpstreamApiError(429, "limited", retry_after="12.5").retry_after_seconds,
            12.5,
        )

    def test_get_error_details_supports_structured_and_legacy_errors(self):
        self.assertEqual(
            get_error_details(UpstreamApiError(429, "rate limited")),
            (429, "rate limited"),
        )
        self.assertEqual(get_error_details(Exception(400, "legacy")), (400, "legacy"))
        self.assertEqual(get_error_details(RuntimeError("unknown")), (500, "unknown"))


class TestConfigPersistence(unittest.TestCase):
    def test_optional_bool_is_parsed_from_database_text(self):
        self.assertIs(
            _parse_db_value(
                "ADMIN_COOKIE_SECURE",
                "true",
                Optional[bool],
            ),
            True,
        )
        self.assertIsNone(
            _parse_db_value(
                "ADMIN_COOKIE_SECURE",
                "",
                Optional[bool],
            )
        )

    def test_hidden_models_are_normalized_and_deduplicated(self):
        self.assertEqual(
            normalize_hidden_models(
                " models/gemini-2.5-pro, gemini-2.5-flash,"
                "models/gemini-2.5-pro,, "
            ),
            ["gemini-2.5-pro", "gemini-2.5-flash"],
        )
        self.assertEqual(
            Settings(_env_file=None, HIDDEN_MODELS=["models/model-a", " model-b "])
            .HIDDEN_MODELS,
            ["model-a", "model-b"],
        )

    def test_hidden_models_are_normalized_before_config_update(self):
        normalized = ["gemini-2.5-pro", "gemini-2.5-flash-search"]
        existing_settings = [
            {
                "key": "HIDDEN_MODELS",
                "value": json.dumps(normalized),
                "description": "HIDDEN_MODELS配置项",
            }
        ]

        with (
            patch.object(settings, "HIDDEN_MODELS", []),
            patch(
                "app.service.config.config_service.get_all_settings",
                new=AsyncMock(return_value=existing_settings),
            ),
            patch(
                "app.service.config.config_service.reset_key_manager_instance",
                new=AsyncMock(),
            ),
            patch(
                "app.service.config.config_service.get_key_manager_instance",
                new=AsyncMock(),
            ),
            patch.object(
                ConfigService,
                "get_config",
                new=AsyncMock(return_value={}),
            ),
        ):
            result = asyncio.run(
                ConfigService.update_config(
                    {
                        "HIDDEN_MODELS": [
                            " models/gemini-2.5-pro ",
                            "gemini-2.5-flash-search",
                            "models/gemini-2.5-pro",
                        ]
                    }
                )
            )

            self.assertEqual(result, {})
            self.assertEqual(settings.HIDDEN_MODELS, normalized)

    def test_key_routing_config_is_normalized(self):
        self.assertEqual(
            normalize_key_routing_strategy("round-robin"),
            "load_balance",
        )
        self.assertEqual(
            normalize_key_routing_strategy("weighted_average"),
            "weighted",
        )
        self.assertEqual(
            normalize_api_key_weights('{"key-a": 3, "key-b": "2"}'),
            {"key-a": 3, "key-b": 2},
        )
        with self.assertRaises(ValueError):
            normalize_key_routing_strategy("unknown")
        with self.assertRaises(ValueError):
            normalize_api_key_weights({"key-a": 0})

    def test_key_weights_are_parsed_from_database_json(self):
        self.assertEqual(
            _parse_db_value(
                "API_KEY_WEIGHTS",
                '{"key-a": 3, "key-b": 1}',
                Settings.__annotations__["API_KEY_WEIGHTS"],
            ),
            {"key-a": 3, "key-b": 1},
        )

    def test_postgresql_settings_require_complete_valid_configuration(self):
        valid_config = {
            "DATABASE_TYPE": "postgresql",
            "PGSQL_HOST": "db.example",
            "PGSQL_PORT": 5432,
            "PGSQL_USER": "gemini",
            "PGSQL_PASSWORD": "secret",
            "PGSQL_DATABASE": "gemini_balance",
        }

        for override in (
            {"PGSQL_HOST": ""},
            {"PGSQL_PASSWORD": ""},
            {"PGSQL_PORT": 0},
            {"PGSQL_PORT": 70000},
        ):
            with self.subTest(override=override):
                with self.assertRaises(ValidationError):
                    Settings(
                        _env_file=None,
                        **{**valid_config, **override},
                    )

    def test_postgresql_urls_escape_credentials_and_map_ssl_modes(self):
        config = SimpleNamespace(
            PGSQL_USER="user name",
            PGSQL_PASSWORD="p@ss:/ word",
            PGSQL_DATABASE="db name/ops",
            PGSQL_HOST="db.example",
            PGSQL_PORT=5432,
            PGSQL_SSL_MODE="verify-full",
        )

        sync_url, async_url = build_postgresql_urls(config)
        self.assertEqual(
            sync_url,
            "postgresql+psycopg2://user%20name:p%40ss%3A%2F%20word@"
            "db.example:5432/db%20name%2Fops?sslmode=verify-full",
        )
        self.assertEqual(
            async_url,
            "postgresql+asyncpg://user%20name:p%40ss%3A%2F%20word@"
            "db.example:5432/db%20name%2Fops?ssl=true",
        )

        config.PGSQL_SSL_MODE = "disable"
        sync_url, async_url = build_postgresql_urls(config)
        self.assertTrue(sync_url.endswith("?sslmode=disable"))
        self.assertTrue(async_url.endswith("?ssl=false"))

        config.PGSQL_SSL_MODE = ""
        sync_url, async_url = build_postgresql_urls(config)
        self.assertNotIn("?", sync_url)
        self.assertNotIn("?", async_url)


class TestKeyManagerRouting(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.manager = KeyManager(["key-a", "key-b"], ["vertex-a", "vertex-b"])

    async def test_load_balance_uses_round_robin_and_skips_cooling_key(self):
        self.manager.key_routing_strategy = "load_balance"
        self.assertEqual(await self.manager.get_next_working_key(), "key-a")
        self.assertEqual(await self.manager.get_next_working_key(), "key-b")

        self.manager.key_cooldowns["key-a"] = time.time() + 60
        self.assertEqual(await self.manager.get_next_working_key(), "key-b")

    async def test_weighted_routing_respects_key_weights(self):
        self.manager.key_routing_strategy = "weighted"
        self.manager.api_key_weights = {"key-a": 3, "key-b": 1}

        selected = [
            await self.manager.get_next_working_key() for _ in range(8)
        ]
        self.assertEqual(selected.count("key-a"), 6)
        self.assertEqual(selected.count("key-b"), 2)

    async def test_single_key_switches_only_after_it_is_exhausted(self):
        self.manager.key_routing_strategy = "single_key_exhausted"
        self.assertEqual(await self.manager.get_next_working_key(), "key-a")
        self.assertEqual(await self.manager.get_next_working_key(), "key-a")

        next_key = await self.manager.handle_api_failure(
            "key-a",
            1,
            UpstreamApiError(429, "quota exhausted"),
        )
        self.assertEqual(next_key, "key-b")
        self.assertEqual(await self.manager.get_next_working_key(), "key-b")

    async def test_vertex_routing_uses_the_same_strategy(self):
        self.manager.key_routing_strategy = "single_key_exhausted"
        self.assertEqual(
            await self.manager.get_next_working_vertex_key(), "vertex-a"
        )
        self.assertEqual(
            await self.manager.get_next_working_vertex_key(), "vertex-a"
        )


class TestKeyManagerFailureHandling(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.manager = KeyManager(["key-a", "key-b"], [])
        self.settings_patches = [
            patch.object(settings, "MAX_RETRIES", 3),
            patch.object(settings, "MAX_FAILURES", 3),
            patch.object(settings, "KEY_COOLDOWN_SECONDS", 60),
            patch.object(settings, "KEY_SERVER_ERROR_COOLDOWN_SECONDS", 5),
        ]
        for settings_patch in self.settings_patches:
            settings_patch.start()

    async def asyncTearDown(self):
        for settings_patch in reversed(self.settings_patches):
            settings_patch.stop()

    async def test_auth_errors_disable_key(self):
        await self.manager.handle_api_failure(
            "key-a", 1, UpstreamApiError(401, "unauthorized")
        )
        self.assertIn("key-a", self.manager.disabled_keys)
        self.assertEqual(self.manager.key_failure_counts["key-a"], 3)

    async def test_rate_limit_sets_cooldown_without_permanent_failure(self):
        await self.manager.handle_api_failure(
            "key-a",
            1,
            UpstreamApiError(429, "limited", retry_after="120"),
        )
        self.assertEqual(self.manager.key_failure_counts["key-a"], 0)
        self.assertGreater(self.manager.key_cooldowns["key-a"], time.time() + 100)

    async def test_server_and_network_errors_set_short_cooldown(self):
        await self.manager.handle_api_failure(
            "key-a", 1, UpstreamApiError(503, "unavailable")
        )
        self.assertEqual(self.manager.key_failure_counts["key-a"], 0)
        self.assertGreater(self.manager.key_cooldowns["key-a"], time.time())

        await self.manager.handle_api_failure(
            "key-b", 1, UpstreamApiError(0, "network")
        )
        self.assertEqual(self.manager.key_failure_counts["key-b"], 0)
        self.assertGreater(self.manager.key_cooldowns["key-b"], time.time())

    async def test_non_retryable_client_errors_do_not_penalize_key(self):
        await self.manager.handle_api_failure(
            "key-a", 1, UpstreamApiError(400, "bad request")
        )
        self.assertEqual(self.manager.key_failure_counts["key-a"], 0)
        self.assertNotIn("key-a", self.manager.key_cooldowns)
        self.assertNotIn("key-a", self.manager.disabled_keys)


class TestRetryHandler(unittest.IsolatedAsyncioTestCase):
    async def test_retries_retryable_errors_with_a_new_key(self):
        manager = AsyncMock()
        manager.handle_api_failure.return_value = "key-b"
        attempts = []

        @RetryHandler()
        async def operation(api_key, key_manager):
            attempts.append(api_key)
            if len(attempts) == 1:
                raise UpstreamApiError(429, "limited")
            return "ok"

        result = await operation(api_key="key-a", key_manager=manager)
        self.assertEqual(result, "ok")
        self.assertEqual(attempts, ["key-a", "key-b"])
        manager.handle_api_failure.assert_awaited_once()

    async def test_does_not_retry_non_retryable_errors(self):
        manager = AsyncMock()
        attempts = []

        @RetryHandler()
        async def operation(api_key, key_manager):
            attempts.append(api_key)
            raise UpstreamApiError(400, "bad request")

        with self.assertRaises(UpstreamApiError):
            await operation(api_key="key-a", key_manager=manager)
        self.assertEqual(attempts, ["key-a"])
        manager.handle_api_failure.assert_not_awaited()


class TestAdminAuthentication(unittest.TestCase):
    def setUp(self):
        app = FastAPI()
        app.include_router(config_routes.router)
        self.client = TestClient(app)
        self.full_app_client = TestClient(create_app())
        self.token_patch = patch.object(settings, "AUTH_TOKEN", "secret-token")
        self.token_patch.start()

    def tearDown(self):
        self.token_patch.stop()

    def test_management_endpoint_requires_authentication(self):
        response = self.client.get("/api/config")
        self.assertEqual(response.status_code, 401)

    def test_bearer_token_authenticates_management_endpoint(self):
        with patch(
            "app.router.config_routes.ConfigService.get_config",
            new=AsyncMock(return_value={"ok": True}),
        ):
            response = self.client.get(
                "/api/config",
                headers={"Authorization": "Bearer secret-token"},
            )
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json(), {"ok": True})

    def test_public_auth_page_renders(self):
        response = self.full_app_client.get("/")
        self.assertEqual(response.status_code, 200)
        self.assertIn("Gemini Balance", response.text)

    def test_authenticated_keys_page_renders(self):
        key_manager = AsyncMock()
        key_manager.get_keys_by_status.return_value = {
            "valid_keys": {"key-a": {}},
            "invalid_keys": {"key-b": {}},
        }
        api_stats = {
            "calls_1m": {"total": 1, "success": 1, "failure": 0},
            "calls_1h": {"total": 2, "success": 2, "failure": 0},
            "calls_24h": {"total": 3, "success": 3, "failure": 0},
            "calls_month": {"total": 4, "success": 4, "failure": 0},
        }
        with (
            patch(
                "app.router.routes.get_key_manager_instance",
                new=AsyncMock(return_value=key_manager),
            ),
            patch(
                "app.router.routes.StatsService.get_api_usage_stats",
                new=AsyncMock(return_value=api_stats),
            ),
        ):
            response = self.full_app_client.get(
                "/keys",
                cookies={"auth_token": "secret-token"},
            )

        self.assertEqual(response.status_code, 200)
        self.assertIn("总计: 2", response.text)

    def test_keys_page_renders_fallback_when_data_services_fail(self):
        with patch(
            "app.router.routes.get_key_manager_instance",
            new=AsyncMock(side_effect=RuntimeError("database unavailable")),
        ):
            response = self.full_app_client.get(
                "/keys",
                cookies={"auth_token": "secret-token"},
            )

        self.assertEqual(response.status_code, 200)
        self.assertIn("总计: 0", response.text)

    def test_authenticated_config_and_logs_pages_render(self):
        for path in ("/config", "/logs"):
            with self.subTest(path=path):
                response = self.full_app_client.get(
                    path,
                    cookies={"auth_token": "secret-token"},
                )
                self.assertEqual(response.status_code, 200)
                self.assertIn("<!DOCTYPE html>", response.text)

    def test_cross_site_cookie_mutation_is_rejected(self):
        response = self.client.post(
            "/api/config/reset",
            cookies={"auth_token": "secret-token"},
            headers={"Origin": "https://attacker.example"},
        )
        self.assertEqual(response.status_code, 403)

    def test_full_app_allows_bearer_authentication_without_redirect(self):
        client = TestClient(create_app())
        with patch(
            "app.router.config_routes.ConfigService.get_config",
            new=AsyncMock(return_value={"ok": True}),
        ):
            response = client.get(
                "/api/config",
                headers={"Authorization": "Bearer secret-token"},
            )
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json(), {"ok": True})


class TestRequestCompatibility(unittest.TestCase):
    def test_openai_tool_schema_drops_gemini_unsupported_fields_recursively(self):
        request = ChatRequest(
            model="gemini-2.5-flash-lite",
            messages=[{"role": "user", "content": "Call the ping tool"}],
            tools=[
                {
                    "type": "function",
                    "function": {
                        "name": "ping",
                        "description": "Nested schema compatibility test",
                        "strict": True,
                        "parameters": {
                            "type": "object",
                            "additionalProperties": False,
                            "properties": {
                                "value": {
                                    "type": "object",
                                    "additionalProperties": False,
                                    "properties": {
                                        "strict": {"type": "string"},
                                        "additionalProperties": {"type": "string"},
                                    },
                                },
                                "items": {
                                    "type": "array",
                                    "items": {
                                        "type": "object",
                                        "additionalProperties": False,
                                        "properties": {"name": {"type": "string"}},
                                    },
                                },
                            },
                            "required": ["value"],
                        },
                    },
                }
            ],
        )

        tools = build_openai_tools(request, request.messages)
        function = tools[0]["functionDeclarations"][0]
        self.assertNotIn("strict", function)
        self.assertNotIn("additionalProperties", function["parameters"])
        self.assertNotIn(
            "additionalProperties",
            function["parameters"]["properties"]["value"],
        )
        self.assertNotIn(
            "additionalProperties",
            function["parameters"]["properties"]["items"]["items"],
        )
        self.assertEqual(
            set(function["parameters"]["properties"]["value"]["properties"]),
            {"strict", "additionalProperties"},
        )

    def test_native_gemini_and_vertex_tool_schema_is_cleaned(self):
        payload = {
            "tools": [
                {
                    "functionDeclarations": [
                        {
                            "name": "ping",
                            "strict": True,
                            "parameters": {
                                "type": "object",
                                "additionalProperties": False,
                                "properties": {
                                    "value": {
                                        "type": "string",
                                        "examples": ["hello"],
                                    }
                                },
                            },
                        }
                    ]
                }
            ]
        }

        for builder in (build_gemini_tools, build_vertex_tools):
            with self.subTest(builder=builder.__module__):
                tools = builder("gemini-2.5-flash-lite", payload)
                function = tools[0]["functionDeclarations"][0]
                self.assertNotIn("strict", function)
                self.assertNotIn("additionalProperties", function["parameters"])
                self.assertNotIn(
                    "examples",
                    function["parameters"]["properties"]["value"],
                )

    def test_schema_cleaner_preserves_arbitrary_property_names(self):
        schema = {
            "type": "object",
            "properties": {
                "strict": {"type": "string"},
                "additionalProperties": {"type": "boolean"},
            },
        }

        self.assertEqual(clean_gemini_json_schema(schema), schema)

    def test_model_alias_and_combined_suffixes_resolve(self):
        with patch.object(
            settings,
            "MODEL_ALIASES",
            {"fast": "gemini-2.5-flash"},
        ):
            self.assertEqual(
                resolve_model_name("fast-search-image-non-thinking"),
                "gemini-2.5-flash",
            )

    def test_combined_suffixes_are_supported_and_enable_search(self):
        with (
            patch.object(settings, "MODEL_ALIASES", {"fast": "gemini-2.5-flash"}),
            patch.object(settings, "SEARCH_MODELS", ["gemini-2.5-flash"]),
            patch.object(settings, "IMAGE_MODELS", ["gemini-2.5-flash"]),
            patch.object(settings, "THINKING_MODELS", ["gemini-2.5-flash"]),
        ):
            model = "fast-search-image-non-thinking"
            self.assertTrue(
                asyncio.run(ModelService().check_model_support(model))
            )
            tools = build_gemini_tools(
                model,
                {"contents": [{"role": "user", "parts": [{"text": "hello"}]}]},
            )
            self.assertEqual(tools, [{"googleSearch": {}}])

    def test_unknown_gemini_generation_fields_are_forwarded(self):
        request = GeminiRequest(
            contents=[GeminiContent(role="user", parts=[{"text": "hello"}])],
            generationConfig={
                "temperature": 0.2,
                "futureGenerationField": {"enabled": True},
            },
        )
        payload = _build_payload("gemini-2.5-flash", request)
        self.assertEqual(
            payload["generationConfig"]["futureGenerationField"],
            {"enabled": True},
        )

    def test_tool_choice_maps_to_gemini_function_calling_config(self):
        request = ChatRequest(
            model="gemini-2.5-flash-lite",
            messages=[{"role": "user", "content": "Call ping"}],
            tools=[
                {
                    "type": "function",
                    "function": {
                        "name": "ping",
                        "parameters": {
                            "type": "object",
                            "properties": {"value": {"type": "string"}},
                        },
                    },
                }
            ],
            tool_choice={"type": "function", "function": {"name": "ping"}},
        )

        tools = build_openai_tools(request, request.messages)
        self.assertEqual(
            _build_tool_config(request, tools),
            {
                "functionCallingConfig": {
                    "mode": "ANY",
                    "allowedFunctionNames": ["ping"],
                }
            },
        )
        payload = build_openai_payload(request, request.messages)
        self.assertEqual(payload["toolConfig"], _build_tool_config(request, tools))

    def test_json_response_format_maps_to_gemini_generation_config(self):
        request = ChatRequest(
            model="gemini-2.5-flash-lite",
            messages=[{"role": "user", "content": "Return JSON"}],
            response_format={
                "type": "json_schema",
                "json_schema": {
                    "name": "answer",
                    "strict": True,
                    "schema": {
                        "type": "object",
                        "additionalProperties": False,
                        "properties": {"answer": {"type": "string"}},
                    },
                },
            },
        )

        payload = build_openai_payload(request, request.messages)
        generation_config = payload["generationConfig"]
        self.assertEqual(generation_config["responseMimeType"], "application/json")
        self.assertNotIn(
            "additionalProperties", generation_config["responseSchema"]
        )

    def test_openai_tool_response_sets_tool_calls_finish_reason(self):
        response = {
            "candidates": [
                {
                    "content": {
                        "parts": [
                            {
                                "functionCall": {
                                    "name": "ping",
                                    "args": {"value": "hello"},
                                }
                            }
                        ]
                    }
                }
            ]
        }

        result = OpenAIResponseHandler(config=None).handle_response(
            response,
            "gemini-2.5-flash-lite",
            stream=False,
            finish_reason="stop",
        )
        choice = result["choices"][0]
        self.assertEqual(choice["finish_reason"], "tool_calls")
        self.assertEqual(choice["message"]["tool_calls"][0]["function"]["name"], "ping")

    def test_openai_tool_call_thought_signature_is_replayed(self):
        clear_thought_signatures()
        signature = "signed-gemini-function-call"
        response = {
            "candidates": [
                {
                    "content": {
                        "parts": [
                            {
                                "functionCall": {
                                    "name": "ping",
                                    "args": {"value": "hello"},
                                },
                                "thoughtSignature": signature,
                            }
                        ]
                    }
                }
            ]
        }

        result = OpenAIResponseHandler(config=None).handle_response(
            response,
            "gemini-2.5-flash-lite",
            stream=False,
            finish_reason="stop",
        )
        tool_call = result["choices"][0]["message"]["tool_calls"][0]
        self.assertEqual(tool_call["thought_signature"], signature)

        tool_call.pop("thought_signature")
        converted, _ = OpenAIMessageConverter().convert(
            [
                {
                    "role": "assistant",
                    "content": "",
                    "tool_calls": [tool_call],
                },
                {
                    "role": "tool",
                    "tool_call_id": tool_call["id"],
                    "name": "ping",
                    "content": '{"ok": true}',
                },
            ],
            "gemini-2.5-flash-lite",
        )
        self.assertEqual(
            converted[0]["parts"][0]["thoughtSignature"], signature
        )

    def test_streaming_response_handles_multiple_parts(self):
        response = {
            "candidates": [
                {
                    "content": {
                        "parts": [
                            {"text": "hello "},
                            {"text": "world"},
                            {
                                "functionCall": {
                                    "name": "ping",
                                    "args": {"value": "ok"},
                                }
                            },
                        ]
                    }
                }
            ]
        }

        result = OpenAIResponseHandler(config=None).handle_response(
            response,
            "gemini-2.5-flash-lite",
            stream=True,
            finish_reason=None,
        )
        delta = result["choices"][0]["delta"]
        self.assertEqual(delta["content"], "hello world")
        self.assertEqual(delta["tool_calls"][0]["function"]["name"], "ping")


class TestModelFiltering(unittest.TestCase):
    def test_models_are_classified_into_ai_studio_categories(self):
        cases = [
            ({"name": "models/gemini-3.1-pro"}, "text"),
            ({"name": "models/nano-banana-pro"}, "multimodal"),
            ({"name": "models/gemini-decision-1"}, "decisions"),
            ({"name": "models/deep-research-pro-preview"}, "agent"),
            ({"name": "models/gemini-4-live"}, "live"),
            ({"name": "models/gemini-embedding-2"}, "other"),
            ({"name": "models/gemini-robotics-er-2-preview"}, "other"),
        ]

        for model, expected_category in cases:
            with self.subTest(model=model["name"]):
                self.assertEqual(
                    ModelService.classify_model(model)["category"],
                    expected_category,
                )

    def test_hidden_base_model_is_removed_from_native_and_openai_lists(self):
        payload = {
            "models": [
                {"name": "models/gemini-2.5-flash-lite"},
                {"name": "models/gemini-2.5-pro-preview"},
            ]
        }

        async def fake_get_models(_api_key):
            return {
                "models": [
                    {"name": model["name"]} for model in payload.get("models", [])
                ]
            }

        service = ModelService()
        with (
            patch.object(settings, "FILTERED_MODELS", []),
            patch.object(settings, "FREE_TIER_MODEL_FILTER_ENABLED", False),
            patch.object(settings, "HIDDEN_MODELS", ["gemini-2.5-pro-preview"]),
            patch.object(settings, "CREATE_IMAGE_MODEL", ""),
            patch(
                "app.service.model.model_service.GeminiApiClient.get_models",
                new=AsyncMock(side_effect=fake_get_models),
            ),
        ):
            native_result = asyncio.run(service.get_gemini_models("api-key"))
            openai_result = asyncio.run(
                service.get_gemini_openai_models("api-key")
            )
            request_allowed = asyncio.run(
                service.check_model_support("gemini-2.5-pro-preview")
            )

        self.assertEqual(
            [model["name"] for model in native_result["models"]],
            ["models/gemini-2.5-flash-lite"],
        )
        self.assertEqual(
            [model["id"] for model in openai_result["data"]],
            ["gemini-2.5-flash-lite"],
        )
        self.assertFalse(request_allowed)

    def test_derived_models_can_be_hidden_independently(self):
        payload = {"models": [{"name": "models/gemini-2.5-flash"}]}
        with (
            patch.object(settings, "FILTERED_MODELS", []),
            patch.object(settings, "FREE_TIER_MODEL_FILTER_ENABLED", False),
            patch.object(
                settings,
                "HIDDEN_MODELS",
                [
                    "gemini-2.5-flash-search",
                    "gemini-2.5-flash-image",
                    "gemini-2.5-flash-non-thinking",
                    "imagen-3.0-generate-002-chat",
                ],
            ),
            patch.object(settings, "SEARCH_MODELS", ["gemini-2.5-flash"]),
            patch.object(settings, "IMAGE_MODELS", ["gemini-2.5-flash"]),
            patch.object(settings, "THINKING_MODELS", ["gemini-2.5-flash"]),
            patch.object(
                settings, "CREATE_IMAGE_MODEL", "imagen-3.0-generate-002"
            ),
        ):
            result = asyncio.run(
                ModelService().convert_to_openai_models_format(payload)
            )

        self.assertEqual(
            [model["id"] for model in result["data"]],
            ["gemini-2.5-flash"],
        )

    def test_ui_model_payload_keeps_hidden_models_disabled(self):
        payload = {"models": [{"name": "models/gemini-2.5-flash"}]}
        with (
            patch.object(settings, "FILTERED_MODELS", []),
            patch.object(settings, "FREE_TIER_MODEL_FILTER_ENABLED", False),
            patch.object(
                settings,
                "HIDDEN_MODELS",
                ["gemini-2.5-flash", "gemini-2.5-flash-search"],
            ),
            patch.object(settings, "SEARCH_MODELS", ["gemini-2.5-flash"]),
            patch.object(settings, "IMAGE_MODELS", []),
            patch.object(settings, "THINKING_MODELS", []),
            patch.object(settings, "CREATE_IMAGE_MODEL", ""),
        ):
            result = asyncio.run(
                ModelService().convert_to_openai_models_format(
                    payload,
                    apply_hidden_filter=False,
                    include_visibility_metadata=True,
                )
            )

        self.assertEqual(
            [(model["id"], model["enabled"]) for model in result["data"]],
            [
                ("gemini-2.5-flash", False),
                ("gemini-2.5-flash-search", False),
            ],
        )
        self.assertEqual(
            [model["category"] for model in result["data"]],
            ["text", "text"],
        )
        self.assertTrue(result["data"][1]["is_derived"])

    def test_derived_image_model_uses_multimodal_category(self):
        payload = {"models": [{"name": "models/gemini-2.5-flash"}]}
        with (
            patch.object(settings, "FILTERED_MODELS", []),
            patch.object(settings, "FREE_TIER_MODEL_FILTER_ENABLED", False),
            patch.object(settings, "HIDDEN_MODELS", []),
            patch.object(settings, "SEARCH_MODELS", []),
            patch.object(settings, "IMAGE_MODELS", ["gemini-2.5-flash"]),
            patch.object(settings, "THINKING_MODELS", []),
            patch.object(settings, "CREATE_IMAGE_MODEL", ""),
        ):
            result = asyncio.run(
                ModelService().convert_to_openai_models_format(
                    payload,
                    apply_hidden_filter=False,
                    include_visibility_metadata=True,
                )
            )

        self.assertEqual(
            [
                (model["id"], model["category"], model["category_label"])
                for model in result["data"]
            ],
            [
                ("gemini-2.5-flash", "text", "文本输出模型"),
                (
                    "gemini-2.5-flash-image",
                    "multimodal",
                    "多模态生成模型",
                ),
            ],
        )

    def test_chat_suffix_is_only_valid_for_create_image_model(self):
        service = ModelService()
        with (
            patch.object(settings, "FILTERED_MODELS", []),
            patch.object(settings, "FREE_TIER_MODEL_FILTER_ENABLED", False),
            patch.object(settings, "HIDDEN_MODELS", []),
            patch.object(
                settings, "CREATE_IMAGE_MODEL", "imagen-3.0-generate-002"
            ),
        ):
            self.assertFalse(
                asyncio.run(
                    service.check_model_support("gemini-2.5-flash-chat")
                )
            )
            self.assertTrue(
                asyncio.run(
                    service.check_model_support(
                        "imagen-3.0-generate-002-chat"
                    )
                )
            )

    def test_hidden_native_model_route_returns_400(self):
        app = FastAPI()
        app.include_router(gemini_routes.router)

        async def fake_key():
            return "upstream-key"

        async def fake_key_manager():
            return AsyncMock()

        async def fake_chat_service():
            return AsyncMock()

        app.dependency_overrides[gemini_routes.get_next_working_key] = fake_key
        app.dependency_overrides[gemini_routes.get_key_manager] = (
            fake_key_manager
        )
        app.dependency_overrides[gemini_routes.get_chat_service] = (
            fake_chat_service
        )

        with (
            patch.object(settings, "AUTH_TOKEN", "secret-token"),
            patch.object(settings, "FILTERED_MODELS", []),
            patch.object(settings, "FREE_TIER_MODEL_FILTER_ENABLED", False),
            patch.object(settings, "HIDDEN_MODELS", ["gemini-2.5-flash-lite"]),
        ):
            response = TestClient(app).post(
                "/gemini/v1beta/models/"
                "gemini-2.5-flash-lite:generateContent?key=secret-token",
                json={
                    "contents": [
                        {"role": "user", "parts": [{"text": "hello"}]}
                    ]
                },
            )

        self.assertEqual(response.status_code, 400)
        self.assertEqual(
            response.json()["detail"],
            "Model gemini-2.5-flash-lite is not supported",
        )

    def test_free_tier_filter_can_be_disabled(self):
        payload = {
            "models": [
                {"name": "models/gemini-2.5-flash-lite"},
                {"name": "models/gemini-2.5-pro-preview"},
            ]
        }
        with (
            patch.object(settings, "FILTERED_MODELS", []),
            patch.object(settings, "FREE_TIER_MODEL_FILTER_ENABLED", False),
            patch.object(settings, "CREATE_IMAGE_MODEL", ""),
        ):
            result = asyncio.run(
                ModelService().convert_to_openai_models_format(payload)
            )

        self.assertEqual(
            [model["id"] for model in result["data"]],
            ["gemini-2.5-flash-lite", "gemini-2.5-pro-preview"],
        )

    def test_free_tier_filter_only_keeps_configured_models(self):
        payload = {
            "models": [
                {"name": "models/gemini-2.5-flash-lite"},
                {"name": "models/gemini-2.5-pro-preview"},
            ]
        }
        with (
            patch.object(settings, "FILTERED_MODELS", []),
            patch.object(settings, "FREE_TIER_MODEL_FILTER_ENABLED", True),
            patch.object(settings, "FREE_TIER_MODELS", ["gemini-2.5-flash-lite"]),
            patch.object(settings, "CREATE_IMAGE_MODEL", ""),
        ):
            result = asyncio.run(
                ModelService().convert_to_openai_models_format(payload)
            )

        self.assertEqual(
            [model["id"] for model in result["data"]],
            ["gemini-2.5-flash-lite"],
        )

    def test_filtered_model_request_is_rejected_but_alias_suffixes_work(self):
        service = ModelService()
        with (
            patch.object(settings, "FILTERED_MODELS", []),
            patch.object(settings, "FREE_TIER_MODEL_FILTER_ENABLED", True),
            patch.object(settings, "FREE_TIER_MODELS", ["gemini-2.5-flash"]),
            patch.object(settings, "MODEL_ALIASES", {"fast": "gemini-2.5-flash"}),
            patch.object(settings, "SEARCH_MODELS", ["gemini-2.5-flash"]),
            patch.object(settings, "IMAGE_MODELS", ["gemini-2.5-flash"]),
            patch.object(settings, "THINKING_MODELS", ["gemini-2.5-flash"]),
        ):
            self.assertFalse(
                asyncio.run(service.check_model_support("gemini-2.5-pro"))
            )
            self.assertTrue(
                asyncio.run(
                    service.check_model_support("fast-search-image-non-thinking")
                )
            )
            self.assertTrue(
                asyncio.run(
                    service.check_model_support(
                        "gemini-2.5-pro", apply_free_tier_filter=False
                    )
                )
            )

    def test_openai_model_list_uses_same_filter(self):
        payload = {
            "object": "list",
            "data": [
                {"id": "gemini-2.5-flash-lite"},
                {"id": "gemini-2.5-pro-preview"},
            ],
        }
        with (
            patch.object(settings, "FILTERED_MODELS", []),
            patch.object(settings, "FREE_TIER_MODEL_FILTER_ENABLED", True),
            patch.object(settings, "FREE_TIER_MODELS", ["gemini-2.5-flash-lite"]),
        ):
            result = ModelService().filter_openai_models(payload)

        self.assertEqual(
            [model["id"] for model in result["data"]],
            ["gemini-2.5-flash-lite"],
        )


class TestResponsesCompatibility(unittest.TestCase):
    def test_responses_request_converts_to_chat_request(self):
        request = ResponsesRequest(
            model="gemini-2.5-flash-lite",
            instructions="Be concise",
            input=[
                {
                    "role": "user",
                    "content": [{"type": "input_text", "text": "Call ping"}],
                }
            ],
            tools=[
                {
                    "type": "function",
                    "name": "ping",
                    "description": "Ping",
                    "parameters": {
                        "type": "object",
                        "properties": {"value": {"type": "string"}},
                    },
                }
            ],
            tool_choice={"type": "function", "name": "ping"},
            text={
                "format": {
                    "type": "json_schema",
                    "name": "answer",
                    "schema": {
                        "type": "object",
                        "properties": {"answer": {"type": "string"}},
                    },
                }
            },
        )

        chat_request = responses_to_chat_request(request)
        self.assertEqual(chat_request.messages[0]["role"], "system")
        self.assertEqual(chat_request.messages[1]["content"][0]["text"], "Call ping")
        self.assertEqual(chat_request.tools[0]["function"]["name"], "ping")
        self.assertEqual(chat_request.response_format["type"], "json_schema")

    def test_responses_function_output_becomes_gemini_function_response(self):
        request = ResponsesRequest(
            model="gemini-2.5-flash-lite",
            input=[
                {
                    "type": "function_call",
                    "call_id": "call_1",
                    "name": "ping",
                    "arguments": '{"value":"hello"}',
                },
                {
                    "type": "function_call_output",
                    "call_id": "call_1",
                    "output": '{"ok": true}',
                },
            ],
        )

        chat_request = responses_to_chat_request(request)
        self.assertEqual(chat_request.messages[1]["role"], "tool")
        self.assertEqual(chat_request.messages[1]["name"], "ping")

        converted, _ = OpenAIMessageConverter().convert(
            chat_request.messages, chat_request.model
        )
        function_response = converted[-1]["parts"][0]["functionResponse"]
        self.assertEqual(function_response["name"], "ping")
        self.assertEqual(function_response["response"], {"ok": True})

    def test_responses_routes_are_registered(self):
        paths = set(create_app().openapi()["paths"])
        self.assertIn("/responses", paths)
        self.assertIn("/v1/responses", paths)
        self.assertIn("/openai/v1/responses", paths)

    def test_responses_non_stream_converts_text_and_function_call(self):
        request = ResponsesRequest(
            model="gemini-2.5-flash-lite",
            input="hello",
        )
        chat_completion = {
            "choices": [
                {
                    "message": {
                        "role": "assistant",
                        "content": "hello",
                        "tool_calls": [
                            {
                                "id": "call_1",
                                "type": "function",
                                "function": {
                                    "name": "ping",
                                    "arguments": '{"value":"ok"}',
                                },
                            }
                        ],
                    }
                }
            ],
            "usage": {
                "prompt_tokens": 2,
                "completion_tokens": 3,
                "total_tokens": 5,
            },
        }

        result = chat_completion_to_response(chat_completion, request)
        self.assertEqual(result["object"], "response")
        self.assertEqual(result["output_text"], "hello")
        self.assertEqual(result["output"][1]["type"], "function_call")
        self.assertEqual(result["output"][1]["call_id"], "call_1")
        self.assertEqual(result["usage"]["input_tokens"], 2)

    def test_responses_function_call_thought_signature_round_trip(self):
        clear_thought_signatures()
        signature = "signed-responses-function-call"
        request = ResponsesRequest(
            model="gemini-2.5-flash-lite",
            input="Call ping",
        )
        chat_completion = {
            "choices": [
                {
                    "message": {
                        "role": "assistant",
                        "content": "",
                        "tool_calls": [
                            {
                                "id": "call_1",
                                "type": "function",
                                "thought_signature": signature,
                                "function": {
                                    "name": "ping",
                                    "arguments": '{"value":"ok"}',
                                },
                            }
                        ],
                    }
                }
            ]
        }

        result = chat_completion_to_response(chat_completion, request)
        function_call = result["output"][0]
        self.assertEqual(function_call["thought_signature"], signature)

        function_call.pop("thought_signature")
        follow_up = ResponsesRequest(
            model="gemini-2.5-flash-lite",
            input=[
                function_call,
                {
                    "type": "function_call_output",
                    "call_id": "call_1",
                    "output": '{"ok": true}',
                },
            ],
        )
        chat_request = responses_to_chat_request(follow_up)
        converted, _ = OpenAIMessageConverter().convert(
            chat_request.messages, chat_request.model
        )
        self.assertEqual(
            converted[0]["parts"][0]["thoughtSignature"], signature
        )

    def test_responses_stream_emits_openai_events(self):
        request = ResponsesRequest(
            model="gemini-2.5-flash-lite",
            input="hello",
            stream=True,
        )

        async def chunks():
            yield (
                'data: {"choices":[{"index":0,"delta":{"content":"hello"},'
                '"finish_reason":null}],"usage":{"prompt_tokens":1,'
                '"completion_tokens":1,"total_tokens":2}}'
            )
            yield "data: [DONE]"

        async def collect():
            return [
                event
                async for event in stream_chat_to_response_events(
                    chunks(), request
                )
            ]

        events = asyncio.run(collect())
        joined = "".join(events)
        self.assertIn("event: response.created", joined)
        self.assertIn("event: response.output_text.delta", joined)
        self.assertIn("event: response.completed", joined)
        self.assertIn('"output_text": "hello"', joined)

    def test_responses_stream_emits_function_call_events(self):
        request = ResponsesRequest(
            model="gemini-2.5-flash-lite",
            input="Call ping",
            stream=True,
        )

        async def chunks():
            yield (
                'data: {"choices":[{"index":0,"delta":{"tool_calls":['
                '{"index":0,"id":"call_1","function":'
                '{"name":"ping","arguments":"{\\"value\\":"}}]}}]}'
            )
            yield (
                'data: {"choices":[{"index":0,"delta":{"tool_calls":['
                '{"index":0,"function":{"arguments":"\\"ok\\"}"}}]}}]}'
            )
            yield "data: [DONE]"

        async def collect():
            return [
                event
                async for event in stream_chat_to_response_events(
                    chunks(), request
                )
            ]

        events = asyncio.run(collect())
        joined = "".join(events)
        self.assertIn("event: response.function_call_arguments.delta", joined)
        self.assertIn("event: response.function_call_arguments.done", joined)
        self.assertIn('"name": "ping"', joined)
        self.assertIn('"call_id": "call_1"', joined)

    def test_responses_stream_preserves_function_call_signature(self):
        clear_thought_signatures()
        request = ResponsesRequest(
            model="gemini-2.5-flash-lite",
            input="Call ping",
            stream=True,
        )
        signature = "signed-stream-function-call"

        async def chunks():
            yield (
                'data: {"choices":[{"index":0,"delta":{"tool_calls":['
                '{"index":0,"id":"call_1","thought_signature":"'
                + signature
                + '","function":{"name":"ping","arguments":"{}"}}]}}]}'
            )
            yield "data: [DONE]"

        async def collect():
            return [
                event
                async for event in stream_chat_to_response_events(
                    chunks(), request
                )
            ]

        events = asyncio.run(collect())
        joined = "".join(events)
        self.assertIn(f'"thought_signature": "{signature}"', joined)

    def test_responses_stream_failure_emits_terminal_failed_event(self):
        request = ResponsesRequest(
            model="gemini-2.5-flash-lite",
            input="hello",
            stream=True,
        )

        async def chunks():
            yield (
                'data: {"choices":[{"index":0,"delta":{"content":"hello"},'
                '"finish_reason":null}]}'
            )
            raise UpstreamApiError(503, "upstream disconnected")

        async def collect():
            return [
                event
                async for event in stream_chat_to_response_events(
                    chunks(), request
                )
            ]

        events = asyncio.run(collect())
        joined = "".join(events)
        self.assertIn("event: response.created", joined)
        self.assertIn("event: response.failed", joined)
        self.assertIn('"status": "failed"', joined)
        self.assertIn("upstream disconnected", joined)
        self.assertNotIn("event: response.completed", joined)


class TestStreamingRetrySafety(unittest.IsolatedAsyncioTestCase):
    def _request(self):
        return GeminiRequest(
            contents=[GeminiContent(role="user", parts=[{"text": "hello"}])]
        )

    async def test_stream_failure_after_output_does_not_switch_keys(self):
        class FailingStreamClient:
            async def stream_generate_content(self, payload, model, api_key):
                yield (
                    'data: {"candidates":[{"content":{"parts":'
                    '[{"text":"first"}]}}]}'
                )
                raise UpstreamApiError(503, "upstream disconnected")

        manager = AsyncMock()
        service = GeminiChatService(settings.BASE_URL, manager)
        service.api_client = FailingStreamClient()
        chunks = []

        with (
            patch(
                "app.service.chat.gemini_chat_service.add_error_log",
                new=AsyncMock(),
            ),
            patch(
                "app.service.chat.gemini_chat_service.add_request_log",
                new=AsyncMock(),
            ),
        ):
            with self.assertRaises(UpstreamApiError):
                async for chunk in service.stream_generate_content(
                    "gemini-2.5-flash", self._request(), "key-a"
                ):
                    chunks.append(chunk)

        self.assertEqual(len(chunks), 1)
        manager.handle_api_failure.assert_not_awaited()

    async def test_stream_initialization_failure_retries_with_new_key(self):
        class RetryingStreamClient:
            def __init__(self):
                self.calls = []

            async def stream_generate_content(self, payload, model, api_key):
                self.calls.append(api_key)
                if len(self.calls) == 1:
                    raise UpstreamApiError(429, "limited")
                yield (
                    'data: {"candidates":[{"content":{"parts":'
                    '[{"text":"ok"}]}}]}'
                )

        manager = AsyncMock()
        manager.handle_api_failure.return_value = "key-b"
        service = GeminiChatService(settings.BASE_URL, manager)
        client = RetryingStreamClient()
        service.api_client = client
        chunks = []

        with (
            patch(
                "app.service.chat.gemini_chat_service.add_error_log",
                new=AsyncMock(),
            ),
            patch(
                "app.service.chat.gemini_chat_service.add_request_log",
                new=AsyncMock(),
            ),
        ):
            async for chunk in service.stream_generate_content(
                "gemini-2.5-flash", self._request(), "key-a"
            ):
                chunks.append(chunk)

        self.assertEqual(client.calls, ["key-a", "key-b"])
        self.assertEqual(len(chunks), 1)
        manager.handle_api_failure.assert_awaited_once()


class TestVerifySelectedKeys(unittest.IsolatedAsyncioTestCase):
    async def test_response_uses_full_keys_for_frontend_mapping(self):
        chat_service = AsyncMock()
        chat_service.generate_content.side_effect = [
            {"candidates": []},
            UpstreamApiError(400, "bad request"),
        ]
        key_manager = AsyncMock()
        key_manager.reset_key_failure_count.return_value = True
        key_manager.handle_api_failure.return_value = ""

        with patch.object(settings, "MAX_RETRIES", 3):
            response = await verify_selected_keys(
                VerifySelectedKeysRequest(keys=["full-key-a", "full-key-b"]),
                chat_service=chat_service,
                key_manager=key_manager,
                _admin="admin",
            )

        payload = response.body
        self.assertIn(b'"successful_keys":["full-key-a"]', payload)
        self.assertIn(b'"failed_keys":{"full-key-b":', payload)
        key_manager.handle_api_failure.assert_awaited_once()


if __name__ == "__main__":
    unittest.main()
