"""以白名单投影反馈，普通响应不暴露管理身份或处理状态。"""

from ninja import Schema
from pydantic import ConfigDict, Field

from health_service.schemas.internal.feedbacks import FeedbackData, FeedbackPageData, FeedbackReplyData
from health_service.schemas.responses.types import BeijingDateTime


class FeedbackReplyResponse(Schema):
    """公开唯一回复正文及北京时间。"""

    model_config = ConfigDict(from_attributes=True, populate_by_name=True)

    content: str = Field(description="官方回复正文")
    replied_at: BeijingDateTime = Field(alias="repliedAt", description="官方回复时间（北京时间）")


class FeedbackResponse(Schema):
    """公开当前用户可见的反馈详情。"""

    model_config = ConfigDict(from_attributes=True, populate_by_name=True)

    feedback_id: int = Field(alias="feedbackId", description="反馈标识")
    category: str = Field(description="反馈类别")
    content: str = Field(description="反馈正文")
    contact: str | None = Field(description="用户自报联系方式")
    app_version: str | None = Field(alias="appVersion", description="提交时应用版本")
    channel: str = Field(description="提交渠道")
    created_at: BeijingDateTime = Field(alias="createdAt", description="提交时间（北京时间）")
    reply: FeedbackReplyResponse | None = Field(description="单条官方回复；尚无回复为 null")


class ManagerFeedbackResponse(FeedbackResponse):
    """管理详情在普通投影上增加不可变提交用户标识。"""

    user_id: int = Field(alias="userId", description="提交用户主键")


class FeedbackPageResponse(Schema):
    """公开本人的反馈分页。"""

    items: list[FeedbackResponse] = Field(description="当前页反馈")
    total: int = Field(description="符合归属条件的反馈总数")
    offset: int = Field(description="当前分页偏移量")
    limit: int = Field(description="本页条数上限")


class ManagerFeedbackPageResponse(Schema):
    """公开包含提交用户标识的管理分页。"""

    items: list[ManagerFeedbackResponse] = Field(description="当前页反馈")
    total: int = Field(description="符合来源条件的反馈总数")
    offset: int = Field(description="当前分页偏移量")
    limit: int = Field(description="本页条数上限")


def to_feedback_reply_response(reply: FeedbackReplyData) -> FeedbackReplyResponse:
    """转换已求值回复，不引入额外查询。"""
    return FeedbackReplyResponse.model_validate(reply)


def to_feedback_response(feedback: FeedbackData) -> FeedbackResponse:
    """转换普通用户详情并删除内部用户归属字段。"""
    return FeedbackResponse.model_validate(feedback)


def to_manager_feedback_response(feedback: FeedbackData) -> ManagerFeedbackResponse:
    """转换管理详情，仍不公开内部回复人。"""
    return ManagerFeedbackResponse.model_validate(feedback)


def to_feedback_page_response(page: FeedbackPageData) -> FeedbackPageResponse:
    """按原有稳定顺序转换本人分页。"""
    return FeedbackPageResponse(items=[to_feedback_response(item) for item in page.items], total=page.total, offset=page.offset, limit=page.limit)


def to_manager_feedback_page_response(page: FeedbackPageData) -> ManagerFeedbackPageResponse:
    """按原有稳定顺序转换管理分页。"""
    return ManagerFeedbackPageResponse(items=[to_manager_feedback_response(item) for item in page.items], total=page.total, offset=page.offset, limit=page.limit)
