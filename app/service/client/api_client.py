import asyncio
import random
from abc import ABC, abstractmethod
from typing import Any, AsyncGenerator, Dict, Optional

import httpx

from app.config.config import settings
from app.core.constants import DEFAULT_TIMEOUT
from app.exception.upstream import (
    UpstreamApiError,
    extract_upstream_message,
)
from app.log.logger import get_api_client_logger
from app.utils.model_helpers import resolve_model_name

logger = get_api_client_logger()

_shared_clients: Dict[tuple, httpx.AsyncClient] = {}
_shared_clients_lock = asyncio.Lock()


async def _get_shared_client(proxy: Optional[str], timeout: float) -> httpx.AsyncClient:
    key = (proxy, timeout)
    async with _shared_clients_lock:
        client = _shared_clients.get(key)
        if client is None or client.is_closed:
            client = httpx.AsyncClient(
                timeout=httpx.Timeout(timeout, read=timeout),
                proxy=proxy,
                limits=httpx.Limits(
                    max_connections=100, max_keepalive_connections=20
                ),
                follow_redirects=True,
            )
            _shared_clients[key] = client
        return client


async def close_api_clients() -> None:
    async with _shared_clients_lock:
        clients = list(_shared_clients.values())
        _shared_clients.clear()
    for client in clients:
        if not client.is_closed:
            await client.aclose()


class ApiClient(ABC):
    """API客户端基类"""

    @abstractmethod
    async def generate_content(
        self, payload: Dict[str, Any], model: str, api_key: str
    ) -> Dict[str, Any]:
        pass

    @abstractmethod
    async def stream_generate_content(
        self, payload: Dict[str, Any], model: str, api_key: str
    ) -> AsyncGenerator[str, None]:
        pass


class GeminiApiClient(ApiClient):
    """Gemini API客户端"""

    def __init__(self, base_url: str, timeout: int = DEFAULT_TIMEOUT):
        self.base_url = base_url
        self.timeout = timeout

    def _get_real_model(self, model: str) -> str:
        return resolve_model_name(model)

    def _prepare_headers(self, api_key: str) -> Dict[str, str]:
        headers = {"Accept": "application/json", "x-goog-api-key": api_key}
        if settings.CUSTOM_HEADERS:
            headers.update(settings.CUSTOM_HEADERS)
            logger.info(
                "Using custom headers: %s", ", ".join(sorted(settings.CUSTOM_HEADERS))
            )
            headers["x-goog-api-key"] = api_key
        return headers

    def _select_proxy(self, api_key: str) -> Optional[str]:
        proxy_to_use = None
        if settings.PROXIES:
            if settings.PROXIES_USE_CONSISTENCY_HASH_BY_API_KEY:
                proxy_to_use = settings.PROXIES[hash(api_key) % len(settings.PROXIES)]
            else:
                proxy_to_use = random.choice(settings.PROXIES)
            logger.debug(f"Using proxy: {proxy_to_use}")
        return proxy_to_use

    async def request(
        self,
        method: str,
        url: str,
        api_key: str,
        *,
        params: Optional[Dict[str, Any]] = None,
        headers: Optional[Dict[str, str]] = None,
        content: Optional[bytes] = None,
    ) -> httpx.Response:
        """Send a raw Gemini request with the current proxy and header settings."""
        proxy_to_use = self._select_proxy(api_key)
        client = await _get_shared_client(proxy_to_use, self.timeout)
        request_headers = self._prepare_headers(api_key)
        if headers:
            request_headers.update(headers)
            request_headers["x-goog-api-key"] = api_key

        try:
            return await client.request(
                method,
                url,
                params=params,
                headers=request_headers,
                content=content,
            )
        except httpx.RequestError as e:
            raise UpstreamApiError(0, str(e)) from e

    @staticmethod
    def _raise_for_status(
        status_code: int, body: str, retry_after: Optional[str] = None
    ) -> None:
        if 200 <= status_code < 300:
            return
        raise UpstreamApiError(
            status_code,
            extract_upstream_message(body),
            retry_after=retry_after,
            response_body=body,
        )

    async def get_models(self, api_key: str) -> Optional[Dict[str, Any]]:
        """获取可用的 Gemini 模型列表"""
        proxy_to_use = self._select_proxy(api_key)
        client = await _get_shared_client(proxy_to_use, 5)
        headers = self._prepare_headers(api_key)
        url = f"{self.base_url}/models?pageSize=1000"
        try:
            response = await client.get(url, headers=headers)
            self._raise_for_status(
                response.status_code,
                response.text,
                response.headers.get("retry-after"),
            )
            return response.json()
        except httpx.RequestError as e:
            logger.error(f"请求模型列表失败: {e}")
            raise UpstreamApiError(0, str(e)) from e

    async def generate_content(
        self, payload: Dict[str, Any], model: str, api_key: str
    ) -> Dict[str, Any]:
        model = self._get_real_model(model)
        proxy_to_use = self._select_proxy(api_key)
        client = await _get_shared_client(proxy_to_use, self.timeout)
        headers = self._prepare_headers(api_key)
        url = f"{self.base_url}/models/{model}:generateContent"
        try:
            response = await client.post(url, json=payload, headers=headers)
            self._raise_for_status(
                response.status_code,
                response.text,
                response.headers.get("retry-after"),
            )
            response_data = response.json()
            if not response_data.get("candidates"):
                logger.warning("No candidates found in API response")
            return response_data
        except httpx.RequestError as e:
            raise UpstreamApiError(0, str(e)) from e

    async def stream_generate_content(
        self, payload: Dict[str, Any], model: str, api_key: str
    ) -> AsyncGenerator[str, None]:
        model = self._get_real_model(model)
        proxy_to_use = self._select_proxy(api_key)
        client = await _get_shared_client(proxy_to_use, self.timeout)
        headers = self._prepare_headers(api_key)
        headers["Accept"] = "text/event-stream"
        url = f"{self.base_url}/models/{model}:streamGenerateContent?alt=sse"
        try:
            async with client.stream(
                method="POST", url=url, json=payload, headers=headers
            ) as response:
                if not 200 <= response.status_code < 300:
                    error_content = await response.aread()
                    self._raise_for_status(
                        response.status_code,
                        error_content.decode("utf-8", errors="replace"),
                        response.headers.get("retry-after"),
                    )
                async for line in response.aiter_lines():
                    yield line
        except httpx.RequestError as e:
            raise UpstreamApiError(0, str(e)) from e

    async def count_tokens(
        self, payload: Dict[str, Any], model: str, api_key: str
    ) -> Dict[str, Any]:
        model = self._get_real_model(model)
        proxy_to_use = self._select_proxy(api_key)
        client = await _get_shared_client(proxy_to_use, self.timeout)
        headers = self._prepare_headers(api_key)
        url = f"{self.base_url}/models/{model}:countTokens"
        try:
            response = await client.post(url, json=payload, headers=headers)
            self._raise_for_status(
                response.status_code,
                response.text,
                response.headers.get("retry-after"),
            )
            return response.json()
        except httpx.RequestError as e:
            raise UpstreamApiError(0, str(e)) from e

    async def embed_content(
        self, payload: Dict[str, Any], model: str, api_key: str
    ) -> Dict[str, Any]:
        """单一嵌入内容生成"""
        model = self._get_real_model(model)
        proxy_to_use = self._select_proxy(api_key)
        client = await _get_shared_client(proxy_to_use, self.timeout)
        headers = self._prepare_headers(api_key)
        url = f"{self.base_url}/models/{model}:embedContent"
        try:
            response = await client.post(url, json=payload, headers=headers)
            self._raise_for_status(
                response.status_code,
                response.text,
                response.headers.get("retry-after"),
            )
            return response.json()
        except httpx.RequestError as e:
            raise UpstreamApiError(0, str(e)) from e

    async def batch_embed_contents(
        self, payload: Dict[str, Any], model: str, api_key: str
    ) -> Dict[str, Any]:
        """批量嵌入内容生成"""
        model = self._get_real_model(model)
        proxy_to_use = self._select_proxy(api_key)
        client = await _get_shared_client(proxy_to_use, self.timeout)
        headers = self._prepare_headers(api_key)
        url = f"{self.base_url}/models/{model}:batchEmbedContents"
        try:
            response = await client.post(url, json=payload, headers=headers)
            self._raise_for_status(
                response.status_code,
                response.text,
                response.headers.get("retry-after"),
            )
            return response.json()
        except httpx.RequestError as e:
            raise UpstreamApiError(0, str(e)) from e


class OpenaiApiClient(ApiClient):
    """OpenAI API客户端"""

    def __init__(self, base_url: str, timeout: int = DEFAULT_TIMEOUT):
        self.base_url = base_url
        self.timeout = timeout

    def _prepare_headers(self, api_key: str) -> Dict[str, str]:
        headers = {"Authorization": f"Bearer {api_key}"}
        if settings.CUSTOM_HEADERS:
            headers.update(settings.CUSTOM_HEADERS)
            logger.info(
                "Using custom headers: %s", ", ".join(sorted(settings.CUSTOM_HEADERS))
            )
            headers["Authorization"] = f"Bearer {api_key}"
        return headers

    @staticmethod
    def _raise_for_status(
        status_code: int, body: str, retry_after: Optional[str] = None
    ) -> None:
        if 200 <= status_code < 300:
            return
        raise UpstreamApiError(
            status_code,
            extract_upstream_message(body),
            retry_after=retry_after,
            response_body=body,
        )

    async def get_models(self, api_key: str) -> Dict[str, Any]:
        timeout = httpx.Timeout(self.timeout, read=self.timeout)

        proxy_to_use = None
        if settings.PROXIES:
            if settings.PROXIES_USE_CONSISTENCY_HASH_BY_API_KEY:
                proxy_to_use = settings.PROXIES[hash(api_key) % len(settings.PROXIES)]
            else:
                proxy_to_use = random.choice(settings.PROXIES)
            logger.info(f"Using proxy for getting models: {proxy_to_use}")

        headers = self._prepare_headers(api_key)
        async with httpx.AsyncClient(timeout=timeout, proxy=proxy_to_use) as client:
            url = f"{self.base_url}/openai/models"
            try:
                response = await client.get(url, headers=headers)
                self._raise_for_status(
                    response.status_code,
                    response.text,
                    response.headers.get("retry-after"),
                )
                return response.json()
            except httpx.RequestError as e:
                raise UpstreamApiError(0, str(e)) from e

    async def generate_content(
        self, payload: Dict[str, Any], api_key: str
    ) -> Dict[str, Any]:
        timeout = httpx.Timeout(self.timeout, read=self.timeout)
        logger.info(
            f"settings.PROXIES_USE_CONSISTENCY_HASH_BY_API_KEY: {settings.PROXIES_USE_CONSISTENCY_HASH_BY_API_KEY}"
        )
        proxy_to_use = None
        if settings.PROXIES:
            if settings.PROXIES_USE_CONSISTENCY_HASH_BY_API_KEY:
                proxy_to_use = settings.PROXIES[hash(api_key) % len(settings.PROXIES)]
            else:
                proxy_to_use = random.choice(settings.PROXIES)
            logger.info(f"Using proxy for getting models: {proxy_to_use}")

        headers = self._prepare_headers(api_key)
        async with httpx.AsyncClient(timeout=timeout, proxy=proxy_to_use) as client:
            url = f"{self.base_url}/openai/chat/completions"
            try:
                response = await client.post(url, json=payload, headers=headers)
                self._raise_for_status(
                    response.status_code,
                    response.text,
                    response.headers.get("retry-after"),
                )
                return response.json()
            except httpx.RequestError as e:
                raise UpstreamApiError(0, str(e)) from e

    async def stream_generate_content(
        self, payload: Dict[str, Any], api_key: str
    ) -> AsyncGenerator[str, None]:
        timeout = httpx.Timeout(self.timeout, read=self.timeout)
        proxy_to_use = None
        if settings.PROXIES:
            if settings.PROXIES_USE_CONSISTENCY_HASH_BY_API_KEY:
                proxy_to_use = settings.PROXIES[hash(api_key) % len(settings.PROXIES)]
            else:
                proxy_to_use = random.choice(settings.PROXIES)
            logger.info(f"Using proxy for getting models: {proxy_to_use}")

        headers = self._prepare_headers(api_key)
        async with httpx.AsyncClient(timeout=timeout, proxy=proxy_to_use) as client:
            url = f"{self.base_url}/openai/chat/completions"
            try:
                async with client.stream(
                    method="POST", url=url, json=payload, headers=headers
                ) as response:
                    if not 200 <= response.status_code < 300:
                        error_content = await response.aread()
                        self._raise_for_status(
                            response.status_code,
                            error_content.decode("utf-8", errors="replace"),
                            response.headers.get("retry-after"),
                        )
                    async for line in response.aiter_lines():
                        yield line
            except httpx.RequestError as e:
                raise UpstreamApiError(0, str(e)) from e

    async def create_embeddings(
        self, input: str, model: str, api_key: str
    ) -> Dict[str, Any]:
        timeout = httpx.Timeout(self.timeout, read=self.timeout)

        proxy_to_use = None
        if settings.PROXIES:
            if settings.PROXIES_USE_CONSISTENCY_HASH_BY_API_KEY:
                proxy_to_use = settings.PROXIES[hash(api_key) % len(settings.PROXIES)]
            else:
                proxy_to_use = random.choice(settings.PROXIES)
            logger.info(f"Using proxy for getting models: {proxy_to_use}")

        headers = self._prepare_headers(api_key)
        async with httpx.AsyncClient(timeout=timeout, proxy=proxy_to_use) as client:
            url = f"{self.base_url}/openai/embeddings"
            payload = {
                "input": input,
                "model": model,
            }
            try:
                response = await client.post(url, json=payload, headers=headers)
                self._raise_for_status(
                    response.status_code,
                    response.text,
                    response.headers.get("retry-after"),
                )
                return response.json()
            except httpx.RequestError as e:
                raise UpstreamApiError(0, str(e)) from e

    async def generate_images(
        self, payload: Dict[str, Any], api_key: str
    ) -> Dict[str, Any]:
        timeout = httpx.Timeout(self.timeout, read=self.timeout)

        proxy_to_use = None
        if settings.PROXIES:
            if settings.PROXIES_USE_CONSISTENCY_HASH_BY_API_KEY:
                proxy_to_use = settings.PROXIES[hash(api_key) % len(settings.PROXIES)]
            else:
                proxy_to_use = random.choice(settings.PROXIES)
            logger.info(f"Using proxy for getting models: {proxy_to_use}")

        headers = self._prepare_headers(api_key)
        async with httpx.AsyncClient(timeout=timeout, proxy=proxy_to_use) as client:
            url = f"{self.base_url}/openai/images/generations"
            try:
                response = await client.post(url, json=payload, headers=headers)
                self._raise_for_status(
                    response.status_code,
                    response.text,
                    response.headers.get("retry-after"),
                )
                return response.json()
            except httpx.RequestError as e:
                raise UpstreamApiError(0, str(e)) from e
