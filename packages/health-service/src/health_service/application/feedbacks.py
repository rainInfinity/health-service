"""编排反馈归属查询及行锁保护的一次性官方回复。"""

from django.db import transaction

from health_service.application.feedback_exceptions import FeedbackAlreadyReplied, FeedbackInputInvalid, FeedbackNotFound
from health_service.domain.channels import ORDINARY_CHANNELS
from health_service.infrastructure.persistence import feedbacks as persistence
from health_service.schemas.internal.feedbacks import FeedbackData, FeedbackPageData, FeedbackReplyData


def _text(value: str | None, *, maximum: int, required: bool = False) -> str | None:
    """规范化业务字符串并在持久化前验证有效长度。"""
    if value is not None and not isinstance(value, str):
        raise FeedbackInputInvalid
    normalized = value.strip() if value is not None else None
    if not normalized:
        if required:
            raise FeedbackInputInvalid
        return None
    if len(normalized) > maximum:
        raise FeedbackInputInvalid
    return normalized


def _ordinary_channel(channel: str) -> None:
    """拒绝未知和管理来源渠道。"""
    if channel not in ORDINARY_CHANNELS:
        raise FeedbackInputInvalid


def _pagination(offset: int, limit: int) -> None:
    """限制同步用例的分页输入，不仅依赖 HTTP 校验。"""
    if type(offset) is not int or type(limit) is not int or offset < 0 or not 1 <= limit <= 100:
        raise FeedbackInputInvalid


def create_feedback(*, user_id: int, channel: str, category: str, content: str, contact: str | None = None, app_version: str | None = None) -> FeedbackData:
    """绑定服务端归属并原子保存规范化反馈。"""
    _ordinary_channel(channel)
    if category not in {"problem", "suggestion", "other"}:
        raise FeedbackInputInvalid
    content = _text(content, maximum=2000, required=True)
    contact = _text(contact, maximum=200)
    app_version = _text(app_version, maximum=64)
    with transaction.atomic():
        return persistence.create_feedback(user_id=user_id, channel=channel, category=category, content=content, contact=contact, app_version=app_version)


def list_user_feedbacks(*, user_id: int, channel: str, offset: int = 0, limit: int = 20) -> FeedbackPageData:
    """读取当前用户在一个提交渠道中的稳定倒序分页。"""
    _ordinary_channel(channel)
    _pagination(offset, limit)
    return persistence.list_feedbacks(user_id=user_id, channel=channel, offset=offset, limit=limit)


def read_user_feedback(*, user_id: int, channel: str, feedback_id: int) -> FeedbackData:
    """将他人和其他渠道的记录统一视为不存在。"""
    _ordinary_channel(channel)
    feedback = persistence.read_feedback(feedback_id=feedback_id, user_id=user_id, channel=channel)
    if feedback is None:
        raise FeedbackNotFound
    return feedback


def list_manager_feedbacks(*, channel: str | None = None, offset: int = 0, limit: int = 20) -> FeedbackPageData:
    """读取经管理入口鉴权后的跨用户反馈，可按普通来源过滤。"""
    if channel is not None:
        _ordinary_channel(channel)
    _pagination(offset, limit)
    return persistence.list_feedbacks(channel=channel, offset=offset, limit=limit)


def read_manager_feedback(*, feedback_id: int) -> FeedbackData:
    """读取管理详情，权限由逐请求管理入口负责验证。"""
    feedback = persistence.read_feedback(feedback_id=feedback_id)
    if feedback is None:
        raise FeedbackNotFound
    return feedback


def reply_feedback(*, feedback_id: int, manager_id: int, content: str) -> FeedbackReplyData:
    """锁住反馈后一次性写入全部回复字段，重复请求不覆盖。"""
    content = _text(content, maximum=2000, required=True)
    with transaction.atomic():
        feedback = persistence.lock_feedback(feedback_id=feedback_id)
        if feedback is None:
            raise FeedbackNotFound
        if feedback.reply_content is not None:
            raise FeedbackAlreadyReplied
        return persistence.save_reply(feedback=feedback, content=content, manager_id=manager_id)
