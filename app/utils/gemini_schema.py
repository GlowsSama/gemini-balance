from typing import Any


GEMINI_UNSUPPORTED_SCHEMA_FIELDS = {
    "additionalProperties",
    "strict",
    "exclusiveMaximum",
    "exclusiveMinimum",
    "const",
    "examples",
    "contentEncoding",
    "contentMediaType",
    "if",
    "then",
    "else",
    "allOf",
    "anyOf",
    "oneOf",
    "not",
    "definitions",
    "$schema",
    "$id",
    "$ref",
    "$comment",
    "readOnly",
    "writeOnly",
}

_PROPERTY_MAP_KEYS = {"properties"}


def clean_gemini_json_schema(value: Any) -> Any:
    """Remove JSON Schema fields that Gemini FunctionDeclaration rejects."""
    if isinstance(value, list):
        return [clean_gemini_json_schema(item) for item in value]
    if not isinstance(value, dict):
        return value

    cleaned = {}
    for key, child in value.items():
        if key in GEMINI_UNSUPPORTED_SCHEMA_FIELDS:
            continue
        if key in _PROPERTY_MAP_KEYS and isinstance(child, dict):
            # Property names are user data, not schema keywords.
            cleaned[key] = {
                property_name: clean_gemini_json_schema(property_schema)
                for property_name, property_schema in child.items()
            }
        else:
            cleaned[key] = clean_gemini_json_schema(child)

    return cleaned
