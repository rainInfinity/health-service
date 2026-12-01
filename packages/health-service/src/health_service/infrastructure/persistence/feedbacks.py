"""实现反馈 ORM 访问，在持久化边界求值全部公开所需数据。"""

from django.db.models import QuerySet
from django.utils import timezone

from health_service.models import Channel, Feedback
from health_service.schemas.internal.feedbacks import FeedbackData, FeedbackPageData, FeedbackReplyData


def create_feedback(*, user_id: int, channel: str, category: str, content: str, contact: str | None, app_version: str | None) -> FeedbackData:
    """按鉴权确定的归属创建反馈并返回已求值详情。"""
    source, _ = Channel.objects.get_or_create(label=channel)
    feedback = Feedback.objects.create(user_id=user_id, channel=source, category=category, content=content, contact=contact, app_version=app_version)
    return _feedback_data(feedback)


def _feedbacks(*, user_id: int | None = None, channel: str | None = None) -> QuerySet[Feedback]:
    """集中应用归属与来源过滤，不跨渠道合并本人反馈。"""
    rows = Feedback.objects.select_related("channel")
    if user_id is not None:
        rows = rows.filter(user_id=user_id)
    if channel is not None:
        rows = rows.filter(channel__label=channel)
    return rows


def list_feedbacks(*, offset: int, limit: int, user_id: int | None = None, channel: str | None = None) -> FeedbackPageData:
    """在当前同步上下文内完成计数、稳定排序和分页投影。"""
    rows = _feedbacks(user_id=user_id, channel=channel)
    total = rows.count()
    items = [_feedback_data(row) for row in rows.order_by("-created_at", "-id")[offset:offset + limit]]
    return FeedbackPageData(items=items, total=total, offset=offset, limit=limit)


def read_feedback(*, feedback_id: int, user_id: int | None = None, channel: str | None = None) -> FeedbackData | None:
    """只返回相同过滤条件下可见的反馈。"""
    row = _feedbacks(user_id=user_id, channel=channel).filter(pk=feedback_id).first()
    return None if row is None else _feedback_data(row)


def lock_feedback(*, feedback_id: int) -> Feedback | None:
    """在调用方事务内只锁反馈行，避免关联渠道成为额外锁点。"""
    return Feedback.objects.select_for_update().filter(pk=feedback_id).first()


def save_reply(*, feedback: Feedback, content: str, manager_id: int) -> FeedbackReplyData:
    """一次 SQL 写入三个回复字段并维护审计时间。"""
    replied_at = timezone.now()
    feedback.reply_content = content
    feedback.replied_by_id = manager_id
    feedback.replied_at = replied_at
    feedback.save(update_fields={"reply_content", "replied_by", "replied_at"})
    return FeedbackReplyData(content=content, replied_at=replied_at)


def _feedback_data(feedback: Feedback) -> FeedbackData:
    """将已加载反馈及渠道投影为不含模型对象的内部数据。"""
    reply = None
    if feedback.reply_content is not None:
        reply = FeedbackReplyData(content=feedback.reply_content, replied_at=feedback.replied_at)
    return FeedbackData(feedback_id=feedback.pk, user_id=feedback.user_id, category=feedback.category, content=feedback.content, contact=feedback.contact, app_version=feedback.app_version, channel=feedback.channel.label, created_at=feedback.created_at, reply=reply)
