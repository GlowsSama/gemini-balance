from app.config.config import settings


MODEL_PROXY_SUFFIXES = ("-search", "-image", "-non-thinking", "-chat")


def split_model_name(model: str) -> tuple[str, set[str]]:
    """Resolve aliases and return the base model plus proxy-only suffixes."""
    resolved = model
    suffixes: set[str] = set()

    while True:
        changed = False
        alias = settings.MODEL_ALIASES.get(resolved)
        if alias and alias != resolved:
            resolved = alias
            changed = True

        for suffix in MODEL_PROXY_SUFFIXES:
            if resolved.endswith(suffix):
                suffixes.add(suffix[1:])
                resolved = resolved[: -len(suffix)]
                changed = True
                break

        if not changed:
            return resolved, suffixes


def resolve_model_name(model: str) -> str:
    """Resolve a configured alias and remove proxy-only suffixes."""
    resolved, _ = split_model_name(model)
    return resolved


def has_model_suffix(model: str, suffix: str) -> bool:
    """Return whether a proxy-only suffix is present in a model name."""
    _, suffixes = split_model_name(model)
    return suffix.lstrip("-") in suffixes


def get_simple_text_part(response: dict) -> str | None:
    """Return text only when a chunk has one plain text part and no extra fields."""
    candidates = response.get("candidates")
    if not isinstance(candidates, list) or len(candidates) != 1:
        return None

    content = candidates[0].get("content")
    if not isinstance(content, dict):
        return None
    parts = content.get("parts")
    if not isinstance(parts, list) or len(parts) != 1:
        return None

    part = parts[0]
    if not isinstance(part, dict) or set(part) != {"text"}:
        return None
    text = part.get("text")
    return text if isinstance(text, str) and text else None
