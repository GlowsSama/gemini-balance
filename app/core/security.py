import secrets
from typing import Optional
from urllib.parse import urlparse

from fastapi import Header, HTTPException, Request

from app.config.config import settings
from app.log.logger import get_security_logger

logger = get_security_logger()


def _tokens_equal(left: Optional[str], right: Optional[str]) -> bool:
    """Compare secrets without leaking timing information."""
    if not isinstance(left, str) or not isinstance(right, str):
        return False
    if not left or not right:
        return False
    return secrets.compare_digest(left, right)


def verify_auth_token(token: Optional[str]) -> bool:
    return _tokens_equal(token, settings.AUTH_TOKEN)


def is_allowed_api_token(token: Optional[str]) -> bool:
    if not token:
        return False
    if _tokens_equal(token, settings.AUTH_TOKEN):
        return True
    return any(_tokens_equal(token, allowed) for allowed in settings.ALLOWED_TOKENS)


def _is_same_origin_request(request: Request) -> bool:
    """Reject browser requests that explicitly identify as cross-site."""
    fetch_site = request.headers.get("sec-fetch-site")
    if fetch_site and fetch_site not in {"same-origin", "same-site", "none"}:
        return False

    source = request.headers.get("origin") or request.headers.get("referer")
    if not source:
        return True

    source_host = urlparse(source).netloc.lower()
    request_host = request.headers.get("host", "").lower()
    return bool(source_host and request_host and source_host == request_host)


class SecurityService:

    async def verify_key(self, key: str):
        if not is_allowed_api_token(key):
            logger.error("Invalid key")
            raise HTTPException(status_code=401, detail="Invalid key")
        return key

    async def verify_authorization(
        self, authorization: Optional[str] = Header(None)
    ) -> str:
        if not authorization:
            logger.error("Missing Authorization header")
            raise HTTPException(status_code=401, detail="Missing Authorization header")

        if not authorization.startswith("Bearer "):
            logger.error("Invalid Authorization header format")
            raise HTTPException(
                status_code=401, detail="Invalid Authorization header format"
            )

        token = authorization.removeprefix("Bearer ").strip()
        if not is_allowed_api_token(token):
            logger.error("Invalid token")
            raise HTTPException(status_code=401, detail="Invalid token")

        return token

    async def verify_goog_api_key(
        self, x_goog_api_key: Optional[str] = Header(None)
    ) -> str:
        """验证Google API Key"""
        if not x_goog_api_key:
            logger.error("Missing x-goog-api-key header")
            raise HTTPException(status_code=401, detail="Missing x-goog-api-key header")

        if not is_allowed_api_token(x_goog_api_key):
            logger.error("Invalid x-goog-api-key")
            raise HTTPException(status_code=401, detail="Invalid x-goog-api-key")

        return x_goog_api_key

    async def verify_auth_token(
        self, authorization: Optional[str] = Header(None)
    ) -> str:
        if not authorization:
            logger.error("Missing auth_token header")
            raise HTTPException(status_code=401, detail="Missing auth_token header")
        token = authorization.removeprefix("Bearer ").strip()
        if not _tokens_equal(token, settings.AUTH_TOKEN):
            logger.error("Invalid auth_token")
            raise HTTPException(status_code=401, detail="Invalid auth_token")

        return token

    async def verify_admin(
        self,
        request: Request,
        authorization: Optional[str] = Header(None),
        x_admin_token: Optional[str] = Header(None),
    ) -> str:
        """Authenticate a management request using Bearer or the admin cookie."""
        bearer_token = None
        if authorization:
            if not authorization.startswith("Bearer "):
                raise HTTPException(
                    status_code=401, detail="Invalid Authorization header format"
                )
            bearer_token = authorization.removeprefix("Bearer ").strip()

        if bearer_token or x_admin_token:
            token = bearer_token or x_admin_token
            if not _tokens_equal(token, settings.AUTH_TOKEN):
                logger.error("Invalid admin token")
                raise HTTPException(status_code=401, detail="Invalid admin token")
            return token

        cookie_token = request.cookies.get("auth_token")
        if not _tokens_equal(cookie_token, settings.AUTH_TOKEN):
            logger.error("Missing or invalid admin session")
            raise HTTPException(status_code=401, detail="Admin authentication required")

        if request.method not in {"GET", "HEAD", "OPTIONS"} and not _is_same_origin_request(
            request
        ):
            logger.warning("Rejected cross-site admin request to %s", request.url.path)
            raise HTTPException(status_code=403, detail="Cross-site admin request denied")

        return cookie_token

    async def verify_key_or_goog_api_key(
        self, key: Optional[str] = None, x_goog_api_key: Optional[str] = Header(None)
    ) -> str:
        """验证URL中的key或请求头中的x-goog-api-key"""
        # 如果URL中的key有效，直接返回
        if is_allowed_api_token(key):
            return key
        
        # 否则检查请求头中的x-goog-api-key
        if not x_goog_api_key:
            logger.error("Invalid key and missing x-goog-api-key header")
            raise HTTPException(status_code=401, detail="Invalid key and missing x-goog-api-key header")
        
        if not is_allowed_api_token(x_goog_api_key):
            logger.error("Invalid key and invalid x-goog-api-key")
            raise HTTPException(status_code=401, detail="Invalid key and invalid x-goog-api-key")
        
        return x_goog_api_key
