import asyncio
import time
import unittest
from typing import Optional
from unittest.mock import AsyncMock, patch

from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.config.config import _parse_db_value, settings
from app.core.application import create_app
from app.domain.gemini_models import GeminiContent, GeminiRequest, VerifySelectedKeysRequest
from app.domain.openai_models import ChatRequest
from app.exception.upstream import UpstreamApiError, get_error_details
from app.handler.retry_handler import RetryHandler
from app.router import config_routes
from app.router.gemini_routes import verify_selected_keys
from app.service.chat.gemini_chat_service import (
    GeminiChatService,
    _build_payload,
    _build_tools as build_gemini_tools,
)
from app.service.chat.openai_chat_service import _build_tools as build_openai_tools
from app.service.chat.vertex_express_chat_service import (
    _build_tools as build_vertex_tools,
)
from app.service.key.key_manager import KeyManager
from app.service.model.model_service import ModelService
from app.utils.gemini_schema import clean_gemini_json_schema
from app.utils.model_helpers import resolve_model_name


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
