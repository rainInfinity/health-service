"""提供普通渠道反馈及逐请求管理权限保护的查询和单次回复。"""

from collections.abc import Callable
from typing import Annotated

from asgiref.sync import sync_to_async
from django.http import HttpRequest
from ninja import Query, Router
from pydantic import Field

from health_service.api.exceptions import ApiError, ApiErrorCode
from health_service.api.responses import ApiResponse, success_response
from health_service.application import feedbacks
from health_service.application.feedback_exceptions import FeedbackAlreadyReplied, FeedbackInputInvalid, FeedbackNotFound
from health_service.infrastructure.auth.access import ChannelAccessAuth
from health_service.schemas.requests.feedbacks import CreateFeedbackRequest, FeedbackPageRequest, ManagerFeedbackPageRequest, ReplyFeedbackRequest
from health_service.schemas.responses.feedbacks import (
    FeedbackPageResponse, FeedbackReplyResponse, FeedbackResponse,
    ManagerFeedbackPageResponse, ManagerFeedbackResponse,
    to_feedback_page_response, to_feedback_reply_response, to_feedback_response,
    to_manager_feedback_page_response, to_manager_feedback_response,
)

from .common import require_authenticated_channel, require_manager_channel
from .contracts import ERROR_RESPONSES

router = Router(tags=["用户反馈"])
FeedbackId = Annotated[int, Field(gt=0)]


async def _run[ResultT](operation: Callable[..., ResultT], **kwargs) -> ResultT:
    """在线程内执行业务用例并只转换明确的反馈业务异常。"""
    try:
        return await sync_to_async(operation, thread_sensitive=True)(**kwargs)
    except FeedbackNotFound as error:
        raise ApiError(ApiErrorCode.NOT_FOUND) from error
    except FeedbackAlreadyReplied as error:
        raise ApiError(ApiErrorCode.CONFLICT) from error
    except FeedbackInputInvalid as error:
        raise ApiError(ApiErrorCode.INVALID_INPUT) from error


@router.get(
    "/manager/feedbacks", auth=ChannelAccessAuth(),
    response={200: ApiResponse[ManagerFeedbackPageResponse], **ERROR_RESPONSES}, by_alias=True,
)
async def list_manager_feedbacks(request: HttpRequest, query: Query[ManagerFeedbackPageRequest]):
    """逐请求验证当前管理身份后查询跨用户反馈。"""
    require_manager_channel(request, "manager")
    page = await _run(feedbacks.list_manager_feedbacks, channel=query.channel, offset=query.offset, limit=query.limit)
    return success_response(request, to_manager_feedback_page_response(page))


@router.get(
    "/manager/feedbacks/{feedback_id}", auth=ChannelAccessAuth(),
    response={200: ApiResponse[ManagerFeedbackResponse], **ERROR_RESPONSES}, by_alias=True,
)
async def read_manager_feedback(request: HttpRequest, feedback_id: FeedbackId):
    """读取包含提交者标识的管理详情。"""
    require_manager_channel(request, "manager")
    feedback = await _run(feedbacks.read_manager_feedback, feedback_id=feedback_id)
    return success_response(request, to_manager_feedback_response(feedback))


@router.post(
    "/manager/feedbacks/{feedback_id}/reply", auth=ChannelAccessAuth(),
    response={201: ApiResponse[FeedbackReplyResponse], **ERROR_RESPONSES}, by_alias=True,
)
async def reply_feedback(request: HttpRequest, feedback_id: FeedbackId, body: ReplyFeedbackRequest):
    """使用当前管理账号和服务端时间创建唯一回复。"""
    require_manager_channel(request, "manager")
    reply = await _run(feedbacks.reply_feedback, feedback_id=feedback_id, manager_id=request.user.pk, content=body.content)
    return success_response(request, to_feedback_reply_response(reply), status=201)


@router.post(
    "/{channel}/feedbacks", auth=ChannelAccessAuth(),
    response={201: ApiResponse[FeedbackResponse], **ERROR_RESPONSES}, by_alias=True,
)
async def create_feedback(request: HttpRequest, channel: str, body: CreateFeedbackRequest):
    """只使用鉴权用户和普通渠道路径确定反馈归属。"""
    require_authenticated_channel(request, channel)
    feedback = await _run(feedbacks.create_feedback, user_id=request.user.pk, channel=channel, category=body.category, content=body.content, contact=body.contact, app_version=body.app_version)
    return success_response(request, to_feedback_response(feedback), status=201)


@router.get(
    "/{channel}/feedbacks", auth=ChannelAccessAuth(),
    response={200: ApiResponse[FeedbackPageResponse], **ERROR_RESPONSES}, by_alias=True,
)
async def list_user_feedbacks(request: HttpRequest, channel: str, query: Query[FeedbackPageRequest]):
    """仅查询当前用户在路径渠道提交的历史。"""
    require_authenticated_channel(request, channel)
    page = await _run(feedbacks.list_user_feedbacks, user_id=request.user.pk, channel=channel, offset=query.offset, limit=query.limit)
    return success_response(request, to_feedback_page_response(page))


@router.get(
    "/{channel}/feedbacks/{feedback_id}", auth=ChannelAccessAuth(),
    response={200: ApiResponse[FeedbackResponse], **ERROR_RESPONSES}, by_alias=True,
)
async def read_user_feedback(request: HttpRequest, channel: str, feedback_id: FeedbackId):
    """隐藏其他用户和其他提交渠道的反馈。"""
    require_authenticated_channel(request, channel)
    feedback = await _run(feedbacks.read_user_feedback, user_id=request.user.pk, channel=channel, feedback_id=feedback_id)
    return success_response(request, to_feedback_response(feedback))
