from typing import Any, Dict, List, Optional, Union

from pydantic import BaseModel, ConfigDict, Field

from app.core.constants import DEFAULT_TEMPERATURE, DEFAULT_TOP_K, DEFAULT_TOP_P


class GeminiBaseModel(BaseModel):
    """Forward-compatible Gemini payload model."""

    model_config = ConfigDict(extra="allow", populate_by_name=True)


class SafetySetting(GeminiBaseModel):
    category: Optional[str] = None
    threshold: Optional[str] = None


class GenerationConfig(GeminiBaseModel):
    stopSequences: Optional[List[str]] = None
    responseMimeType: Optional[str] = None
    responseSchema: Optional[Dict[str, Any]] = None
    candidateCount: Optional[int] = 1
    maxOutputTokens: Optional[int] = None
    temperature: Optional[float] = DEFAULT_TEMPERATURE
    topP: Optional[float] = DEFAULT_TOP_P
    topK: Optional[int] = DEFAULT_TOP_K
    presencePenalty: Optional[float] = None
    frequencyPenalty: Optional[float] = None
    responseLogprobs: Optional[bool] = None
    logprobs: Optional[int] = None
    thinkingConfig: Optional[Dict[str, Any]] = None
    # TTS相关字段
    responseModalities: Optional[List[str]] = None
    speechConfig: Optional[Dict[str, Any]] = None


class SystemInstruction(GeminiBaseModel):
    role: Optional[str] = "system"
    parts: Union[List[Dict[str, Any]], Dict[str, Any]]


class GeminiContent(GeminiBaseModel):
    role: Optional[str] = None
    parts: List[Dict[str, Any]]


class GeminiRequest(GeminiBaseModel):
    contents: List[GeminiContent] = Field(default_factory=list)
    tools: Optional[Union[List[Dict[str, Any]], Dict[str, Any]]] = Field(
        default_factory=list
    )
    safetySettings: Optional[List[SafetySetting]] = Field(
        default=None, alias="safety_settings"
    )
    generationConfig: Optional[GenerationConfig] = Field(
        default=None, alias="generation_config"
    )
    systemInstruction: Optional[SystemInstruction] = Field(
        default=None, alias="system_instruction"
    )

class ResetSelectedKeysRequest(GeminiBaseModel):
    keys: List[str]
    key_type: str


class VerifySelectedKeysRequest(GeminiBaseModel):
    keys: List[str]


class GeminiEmbedContent(GeminiBaseModel):
    """嵌入内容模型"""

    parts: List[Dict[str, Any]]


class GeminiEmbedRequest(GeminiBaseModel):
    """单一嵌入请求模型"""

    content: GeminiEmbedContent
    taskType: Optional[str] = None
    title: Optional[str] = None
    outputDimensionality: Optional[int] = None


class GeminiBatchEmbedRequest(GeminiBaseModel):
    """批量嵌入请求模型"""

    requests: List[GeminiEmbedRequest]
