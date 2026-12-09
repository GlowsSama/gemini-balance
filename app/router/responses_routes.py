from fastapi import APIRouter, Depends, HTTPException
from fastapi.responses import StreamingResponse

from app.config.config import settings
from app.core.security import SecurityService
from app.domain.openai_models import ResponsesRequest
from app.handler.error_handler import handle_route_errors
from app.handler.retry_handler import RetryHandler
from app.log.logger import get_openai_logger
from app.service.chat.openai_chat_service import OpenAIChatService
from app.service.chat.responses_adapter import (
    chat_completion_to_response,
    responses_to_chat_request,
    stream_chat_to_response_events,
)
from app.service.key.key_manager import KeyManager, get_key_manager_instance
from app.service.model.model_service import ModelService
from app.utils.helpers import redact_key_for_logging

router = APIRouter()
logger = get_openai_logger()

security_service = SecurityService()
model_service = ModelService()


async def get_key_manager():
    return await get_key_manager_instance()


async def get_next_working_key_wrapper(
    key_manager: KeyManager = Depends(get_key_manager),
):
    api_key = await key_manager.get_next_working_key()
    if not api_key:
        raise HTTPException(status_code=503, detail="No valid API keys available")
    return api_key


async def get_openai_chat_service(key_manager: KeyManager = Depends(get_key_manager)):
    return OpenAIChatService(settings.BASE_URL, key_manager)


@router.post("/responses")
@router.post("/v1/responses")
@router.post("/openai/v1/responses")
@RetryHandler(key_arg="api_key")
async def create_response(
    request: ResponsesRequest,
    allowed_token=Depends(security_service.verify_authorization),
    api_key: str = Depends(get_next_working_key_wrapper),
    chat_service: OpenAIChatService = Depends(get_openai_chat_service),
):
    """Provide a compatibility adapter for the OpenAI Responses API."""
    async with handle_route_errors(logger, "create_response"):
        logger.info(f"Handling Responses API request for model: {request.model}")
        logger.info(f"Using allowed token: {redact_key_for_logging(allowed_token)}")
        logger.info(f"Using API key: {redact_key_for_logging(api_key)}")

        if request.previous_response_id:
            raise HTTPException(
                status_code=400,
                detail=(
                    "previous_response_id is not supported because this proxy is "
                    "stateless; include the full conversation in input"
                ),
            )

        if not await model_service.check_model_support(request.model):
            raise HTTPException(
                status_code=400, detail=f"Model {request.model} is not supported"
            )

        chat_request = responses_to_chat_request(request)
        chat_response = await chat_service.create_chat_completion(
            chat_request, api_key
        )
        if not request.stream:
            return chat_completion_to_response(chat_response, request)

        event_stream = stream_chat_to_response_events(chat_response, request)
        try:
            first_event = await event_stream.__anext__()
        except StopAsyncIteration:
            async def empty_stream():
                return
                yield

            return StreamingResponse(empty_stream(), media_type="text/event-stream")

        async def combined():
            yield first_event
            async for event in event_stream:
                yield event

        return StreamingResponse(combined(), media_type="text/event-stream")
