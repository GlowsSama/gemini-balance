from pydantic import BaseModel, ConfigDict
from typing import Any, Dict, List, Optional, Union

from app.core.constants import DEFAULT_MODEL, DEFAULT_TEMPERATURE, DEFAULT_TOP_K, DEFAULT_TOP_P


class ChatRequest(BaseModel):
    model_config = ConfigDict(extra="allow")

    messages: List[dict]
    model: str = DEFAULT_MODEL
    temperature: Optional[float] = DEFAULT_TEMPERATURE
    stream: Optional[bool] = False
    max_tokens: Optional[int] = None
    top_p: Optional[float] = DEFAULT_TOP_P
    top_k: Optional[int] = DEFAULT_TOP_K
    n: Optional[int] = 1
    stop: Optional[Union[List[str],str]] = None
    reasoning_effort: Optional[str] = None
    tools: Optional[Union[List[Dict[str, Any]], Dict[str, Any]]] = []
    tool_choice: Optional[Any] = None
    response_format: Optional[dict] = None


class ResponsesRequest(BaseModel):
    model_config = ConfigDict(extra="allow")

    model: str = DEFAULT_MODEL
    input: Union[str, List[Any]]
    instructions: Optional[str] = None
    stream: Optional[bool] = False
    temperature: Optional[float] = DEFAULT_TEMPERATURE
    top_p: Optional[float] = DEFAULT_TOP_P
    max_output_tokens: Optional[int] = None
    tools: Optional[Union[List[Dict[str, Any]], Dict[str, Any]]] = []
    tool_choice: Optional[Any] = None
    parallel_tool_calls: Optional[bool] = True
    text: Optional[Dict[str, Any]] = None
    metadata: Optional[Dict[str, Any]] = None
    previous_response_id: Optional[str] = None


class EmbeddingRequest(BaseModel):
    model_config = ConfigDict(extra="allow")

    input: Union[str, List[str]]
    model: str = "text-embedding-004"
    encoding_format: Optional[str] = "float"


class ImageGenerationRequest(BaseModel):
    model_config = ConfigDict(extra="allow")

    model: str = "imagen-3.0-generate-002"
    prompt: str = ""
    n: int = 1
    size: Optional[str] = "1024x1024"
    quality: Optional[str] = None
    style: Optional[str] = None
    response_format: Optional[str] = "url"


class TTSRequest(BaseModel):
    model_config = ConfigDict(extra="allow")

    model: str = "gemini-2.5-flash-preview-tts"
    input: str
    voice: str = "Kore"
    response_format: Optional[str] = "wav"
