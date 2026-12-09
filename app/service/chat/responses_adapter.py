import json
import time
import uuid
from typing import Any, AsyncGenerator, Dict, List, Optional

from app.domain.openai_models import ChatRequest, ResponsesRequest
from app.exception.upstream import get_error_details
from app.utils.thought_signature_store import (
    get_thought_signature,
    remember_thought_signature,
)


def _normalize_content(content: Any) -> Any:
    if isinstance(content, str):
        return content
    if not isinstance(content, list):
        return str(content) if content is not None else ""

    normalized = []
    for item in content:
        if isinstance(item, str):
            normalized.append({"type": "text", "text": item})
            continue
        if not isinstance(item, dict):
            continue

        item_type = item.get("type")
        if item_type in {"input_text", "output_text", "text"}:
            text = item.get("text")
            if text:
                normalized.append({"type": "text", "text": text})
        elif item_type in {"input_image", "image_url"}:
            image_url = item.get("image_url")
            if isinstance(image_url, dict):
                image_url = image_url.get("url")
            image_url = image_url or item.get("url")
            if image_url:
                normalized.append(
                    {"type": "image_url", "image_url": {"url": image_url}}
                )
        elif item.get("text"):
            normalized.append({"type": "text", "text": item["text"]})
    return normalized


def _stringify_tool_output(output: Any) -> str:
    if isinstance(output, str):
        return output
    return json.dumps(output, ensure_ascii=False)


def _function_call_names(input_items: List[Any]) -> Dict[str, str]:
    names = {}
    for item in input_items:
        if not isinstance(item, dict) or item.get("type") != "function_call":
            continue
        call_id = item.get("call_id") or item.get("id")
        name = item.get("name")
        if call_id and name:
            names[call_id] = name
    return names


def _normalize_input_item(
    item: Any, function_names: Optional[Dict[str, str]] = None
) -> Optional[Dict[str, Any]]:
    if isinstance(item, str):
        return {"role": "user", "content": item}
    if not isinstance(item, dict):
        return None

    item_type = item.get("type")
    if item_type == "function_call_output":
        call_id = item.get("call_id", "")
        return {
            "role": "tool",
            "tool_call_id": call_id,
            "name": item.get("name")
            or (function_names or {}).get(call_id, ""),
            "content": _stringify_tool_output(item.get("output", "")),
        }
    if item_type == "function_call":
        tool_call = {
            "id": item.get("call_id") or item.get("id") or "",
            "type": "function",
            "function": {
                "name": item.get("name", ""),
                "arguments": item.get("arguments", "{}"),
            },
        }
        signature = (
            item.get("thought_signature")
            or item.get("thoughtSignature")
            or get_thought_signature(tool_call["id"])
        )
        if signature:
            tool_call["thought_signature"] = signature
        return {
            "role": "assistant",
            "content": "",
            "tool_calls": [tool_call],
        }

    role = item.get("role", "user")
    if role == "developer":
        role = "system"
    return {
        "role": role,
        "content": _normalize_content(item.get("content", "")),
    }


def _normalize_tools(tools: Any) -> List[Dict[str, Any]]:
    if isinstance(tools, dict):
        tools = [tools]
    if not isinstance(tools, list):
        return []

    normalized = []
    for tool in tools:
        if not isinstance(tool, dict) or tool.get("type") != "function":
            continue
        function = tool.get("function")
        if not isinstance(function, dict):
            function = {
                key: tool.get(key)
                for key in ("name", "description", "parameters", "strict")
                if key in tool
            }
        normalized.append({"type": "function", "function": function})
    return normalized


def _response_format_from_text(text: Optional[Dict[str, Any]]) -> Optional[dict]:
    if not isinstance(text, dict):
        return None
    output_format = text.get("format")
    if not isinstance(output_format, dict):
        return None

    format_type = output_format.get("type")
    if format_type == "json_object":
        return {"type": "json_object"}
    if format_type == "json_schema":
        schema = output_format.get("schema")
        if not isinstance(schema, dict):
            schema = output_format.get("json_schema", {}).get("schema", {})
        return {
            "type": "json_schema",
            "json_schema": {
                "name": output_format.get("name", "response"),
                "schema": schema,
                "strict": output_format.get("strict", False),
            },
        }
    return None


def responses_to_chat_request(request: ResponsesRequest) -> ChatRequest:
    input_items = request.input if isinstance(request.input, list) else [request.input]
    function_names = _function_call_names(input_items)
    messages = []
    if request.instructions:
        messages.append({"role": "system", "content": request.instructions})
    messages.extend(
        message
        for message in (
            _normalize_input_item(item, function_names) for item in input_items
        )
        if message is not None
    )

    return ChatRequest(
        model=request.model,
        messages=messages,
        temperature=request.temperature,
        stream=request.stream,
        max_tokens=request.max_output_tokens,
        top_p=request.top_p,
        tools=_normalize_tools(request.tools),
        tool_choice=request.tool_choice,
        response_format=_response_format_from_text(request.text),
    )


def _usage_from_chat(usage: Optional[Dict[str, Any]]) -> Dict[str, int]:
    usage = usage or {}
    return {
        "input_tokens": usage.get("prompt_tokens", 0),
        "output_tokens": usage.get("completion_tokens", 0),
        "total_tokens": usage.get("total_tokens", 0),
        "input_tokens_details": {"cached_tokens": 0},
        "output_tokens_details": {"reasoning_tokens": 0},
    }


def make_response_object(
    request: ResponsesRequest,
    output: List[Dict[str, Any]],
    usage: Optional[Dict[str, Any]] = None,
    *,
    response_id: Optional[str] = None,
    status: str = "completed",
    error: Optional[Dict[str, Any]] = None,
) -> Dict[str, Any]:
    response_id = response_id or f"resp_{uuid.uuid4().hex}"
    output_text = "".join(
        content.get("text", "")
        for item in output
        if item.get("type") == "message"
        for content in item.get("content", [])
        if content.get("type") == "output_text"
    )
    return {
        "id": response_id,
        "object": "response",
        "created_at": int(time.time()),
        "status": status,
        "error": error,
        "incomplete_details": None,
        "instructions": request.instructions,
        "max_output_tokens": request.max_output_tokens,
        "model": request.model,
        "output": output,
        "output_text": output_text,
        "parallel_tool_calls": request.parallel_tool_calls,
        "previous_response_id": request.previous_response_id,
        "reasoning": None,
        "store": False,
        "temperature": request.temperature,
        "text": request.text or {"format": {"type": "text"}},
        "tool_choice": request.tool_choice or "auto",
        "tools": request.tools or [],
        "top_p": request.top_p,
        "truncation": "disabled",
        "usage": _usage_from_chat(usage),
        "metadata": request.metadata or {},
    }


def chat_completion_to_response(
    chat_completion: Dict[str, Any], request: ResponsesRequest
) -> Dict[str, Any]:
    output = []
    for choice in chat_completion.get("choices", []):
        message = choice.get("message", {})
        content = message.get("content")
        if content:
            output.append(
                {
                    "id": f"msg_{uuid.uuid4().hex}",
                    "type": "message",
                    "status": "completed",
                    "role": "assistant",
                    "content": [
                        {
                            "type": "output_text",
                            "text": content,
                            "annotations": [],
                            "logprobs": [],
                        }
                    ],
                }
            )
        for tool_call in message.get("tool_calls") or []:
            function = tool_call.get("function", {})
            call_id = tool_call.get("id") or f"call_{uuid.uuid4().hex}"
            signature = (
                tool_call.get("thought_signature")
                or tool_call.get("thoughtSignature")
                or get_thought_signature(call_id)
            )
            if signature:
                remember_thought_signature(call_id, signature)
            output_item = {
                "id": f"fc_{uuid.uuid4().hex}",
                "type": "function_call",
                "status": "completed",
                "call_id": call_id,
                "name": function.get("name", ""),
                "arguments": function.get("arguments", "{}"),
            }
            if signature:
                output_item["thought_signature"] = signature
            output.append(output_item)
    return make_response_object(
        request, output, usage=chat_completion.get("usage")
    )


def _sse(event: Dict[str, Any]) -> str:
    return f"event: {event['type']}\ndata: {json.dumps(event)}\n\n"


async def stream_chat_to_response_events(
    chat_stream: AsyncGenerator[str, None], request: ResponsesRequest
) -> AsyncGenerator[str, None]:
    response_id = f"resp_{uuid.uuid4().hex}"
    sequence = 0
    output_items: List[Dict[str, Any]] = []
    text_item: Optional[Dict[str, Any]] = None
    text = ""
    tool_items: Dict[int, Dict[str, Any]] = {}
    final_usage: Optional[Dict[str, Any]] = None

    def event(event_type: str, **payload: Any) -> str:
        nonlocal sequence
        payload.update({"type": event_type, "sequence_number": sequence})
        sequence += 1
        return _sse(payload)

    yield event(
        "response.created",
        response=make_response_object(
            request, [], response_id=response_id, status="in_progress"
        ),
    )

    try:
        async for line in chat_stream:
            if not line.startswith("data:"):
                continue
            data = line[5:].strip()
            if not data:
                continue
            if data == "[DONE]":
                break
            try:
                chunk = json.loads(data)
            except json.JSONDecodeError:
                continue
            if chunk.get("usage"):
                final_usage = chunk["usage"]

            for choice in chunk.get("choices", []):
                delta = choice.get("delta", {})
                delta_text = delta.get("content") or ""
                if delta_text:
                    if text_item is None:
                        text_item = {
                            "id": f"msg_{uuid.uuid4().hex}",
                            "type": "message",
                            "status": "in_progress",
                            "role": "assistant",
                            "content": [],
                        }
                        output_items.append(text_item)
                        yield event(
                            "response.output_item.added",
                            output_index=len(output_items) - 1,
                            item=text_item,
                        )
                        yield event(
                            "response.content_part.added",
                            item_id=text_item["id"],
                            output_index=len(output_items) - 1,
                            content_index=0,
                            part={
                                "type": "output_text",
                                "text": "",
                                "annotations": [],
                                "logprobs": [],
                            },
                        )
                    text += delta_text
                    yield event(
                        "response.output_text.delta",
                        item_id=text_item["id"],
                        output_index=output_items.index(text_item),
                        content_index=0,
                        delta=delta_text,
                        logprobs=[],
                    )

                for tool_call in delta.get("tool_calls") or []:
                    tool_index = tool_call.get("index", 0)
                    item = tool_items.get(tool_index)
                    function = tool_call.get("function", {})
                    signature = (
                        tool_call.get("thought_signature")
                        or tool_call.get("thoughtSignature")
                        or function.get("thought_signature")
                        or function.get("thoughtSignature")
                    )
                    if item is None:
                        item = {
                            "id": f"fc_{uuid.uuid4().hex}",
                            "type": "function_call",
                            "status": "in_progress",
                            "call_id": tool_call.get("id")
                            or f"call_{uuid.uuid4().hex}",
                            "name": function.get("name", ""),
                            "arguments": "",
                        }
                        if signature:
                            item["thought_signature"] = signature
                        tool_items[tool_index] = item
                        output_items.append(item)
                        yield event(
                            "response.output_item.added",
                            output_index=len(output_items) - 1,
                            item=item,
                        )
                    elif signature and item.get("thought_signature") != signature:
                        item["thought_signature"] = signature
                    if signature:
                        remember_thought_signature(item["call_id"], signature)
                    arguments_delta = function.get("arguments") or ""
                    if arguments_delta:
                        item["arguments"] += arguments_delta
                        yield event(
                            "response.function_call_arguments.delta",
                            item_id=item["id"],
                            output_index=output_items.index(item),
                            delta=arguments_delta,
                        )
    except Exception as exc:
        status_code, message = get_error_details(exc)
        yield event(
            "response.failed",
            response=make_response_object(
                request,
                output_items,
                usage=final_usage,
                response_id=response_id,
                status="failed",
                error={"code": str(status_code), "message": message},
            ),
        )
        return

    if text_item is not None:
        output_index = output_items.index(text_item)
        part = {
            "type": "output_text",
            "text": text,
            "annotations": [],
            "logprobs": [],
        }
        text_item["content"] = [part]
        text_item["status"] = "completed"
        yield event(
            "response.output_text.done",
            item_id=text_item["id"],
            output_index=output_index,
            content_index=0,
            text=text,
            logprobs=[],
        )
        yield event(
            "response.content_part.done",
            item_id=text_item["id"],
            output_index=output_index,
            content_index=0,
            part=part,
        )
        yield event(
            "response.output_item.done",
            output_index=output_index,
            item=text_item,
        )

    for item in tool_items.values():
        item["status"] = "completed"
        output_index = output_items.index(item)
        yield event(
            "response.function_call_arguments.done",
            item_id=item["id"],
            output_index=output_index,
            arguments=item["arguments"],
        )
        yield event(
            "response.output_item.done",
            output_index=output_index,
            item=item,
        )

    yield event(
        "response.completed",
        response=make_response_object(
            request,
            output_items,
            usage=final_usage,
            response_id=response_id,
            status="completed",
        ),
    )
