import json
from email.utils import parsedate_to_datetime
from typing import Any, Optional


class UpstreamApiError(Exception):
    """Structured error returned by an upstream model provider."""

    def __init__(
        self,
        status_code: int,
        message: str,
        *,
        retry_after: Optional[str] = None,
        response_body: Optional[str] = None,
    ):
        super().__init__(status_code, message)
        self.status_code = status_code
        self.message = message
        self.retry_after = retry_after
        self.response_body = response_body or message

    @property
    def retryable(self) -> bool:
        return (
            self.status_code == 0
            or self.status_code in {408, 409, 425, 429}
            or self.status_code >= 500
        )

    @property
    def retry_after_seconds(self) -> Optional[float]:
        if not self.retry_after:
            return None
        try:
            return max(0.0, float(self.retry_after))
        except ValueError:
            try:
                retry_at = parsedate_to_datetime(self.retry_after)
                from datetime import datetime, timezone

                return max(
                    0.0,
                    (retry_at - datetime.now(timezone.utc)).total_seconds(),
                )
            except (TypeError, ValueError, OverflowError):
                return None


def get_error_details(error: Exception) -> tuple[int, str]:
    if isinstance(error, UpstreamApiError):
        return error.status_code, error.message
    status_code = getattr(error, "status_code", None)
    detail = getattr(error, "detail", None)
    if isinstance(status_code, int) and detail is not None:
        return status_code, str(detail)
    if len(error.args) >= 2:
        try:
            return int(error.args[0]), str(error.args[1])
        except (TypeError, ValueError):
            pass
    return 500, str(error)


def extract_upstream_message(body: str) -> str:
    try:
        payload: Any = json.loads(body)
    except (json.JSONDecodeError, TypeError):
        return body.strip() or "Upstream request failed"

    if isinstance(payload, dict):
        error = payload.get("error")
        if isinstance(error, dict) and error.get("message"):
            return str(error["message"])
        if isinstance(error, str):
            return error
        if payload.get("message"):
            return str(payload["message"])
    return body.strip() or "Upstream request failed"
