import threading
import time
from collections import OrderedDict
from typing import Optional


_DEFAULT_TTL_SECONDS = 24 * 60 * 60
_DEFAULT_MAX_ENTRIES = 4096

_lock = threading.Lock()
_signatures: "OrderedDict[str, tuple[float, str]]" = OrderedDict()


def _prune_expired(now: float) -> None:
    expired = [
        call_id
        for call_id, (expires_at, _) in _signatures.items()
        if expires_at <= now
    ]
    for call_id in expired:
        _signatures.pop(call_id, None)


def remember_thought_signature(call_id: Optional[str], signature: Optional[str]) -> None:
    """Keep a Gemini thought signature for a later tool-result request."""
    if not call_id or not signature:
        return

    now = time.monotonic()
    with _lock:
        _prune_expired(now)
        _signatures[call_id] = (now + _DEFAULT_TTL_SECONDS, signature)
        _signatures.move_to_end(call_id)
        while len(_signatures) > _DEFAULT_MAX_ENTRIES:
            _signatures.popitem(last=False)


def get_thought_signature(call_id: Optional[str]) -> Optional[str]:
    if not call_id:
        return None

    now = time.monotonic()
    with _lock:
        _prune_expired(now)
        item = _signatures.get(call_id)
        if item is None:
            return None
        _signatures.move_to_end(call_id)
        return item[1]


def clear_thought_signatures() -> None:
    """Clear cached signatures. Intended for tests and controlled reloads."""
    with _lock:
        _signatures.clear()
