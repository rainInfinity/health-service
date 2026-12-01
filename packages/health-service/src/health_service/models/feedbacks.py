"""保存按提交用户与渠道归属的文字反馈及单次官方回复。"""

from typing import ClassVar

from django.conf import settings
from django.db import models

from .base import AuditModel


class Feedback(AuditModel):
    """将反馈和至多一条官方回复保存在同一行。"""

    class Category(models.TextChoices):
        """定义允许提交的反馈类别。"""

        PROBLEM = "problem", "问题"
        SUGGESTION = "suggestion", "建议"
        OTHER = "other", "其他"

    user = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.PROTECT,
        related_name="feedbacks", db_comment="提交反馈的账号",
    )
    channel = models.ForeignKey(
        "health_service.Channel", on_delete=models.PROTECT,
        related_name="feedbacks", db_comment="反馈提交渠道",
    )
    category = models.CharField(max_length=16, choices=Category.choices, db_comment="反馈类别")
    content = models.TextField(db_comment="去除首尾空白的反馈正文")
    contact = models.CharField(max_length=200, null=True, blank=True, db_comment="用户自报联系方式")
    app_version = models.CharField(max_length=64, null=True, blank=True, db_comment="提交时应用版本")
    reply_content = models.TextField(null=True, blank=True, db_comment="单次官方回复正文")
    replied_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.PROTECT, null=True, blank=True,
        related_name="replied_feedbacks", db_comment="回复管理账号，仅供内部追溯",
    )
    replied_at = models.DateTimeField(null=True, blank=True, db_comment="官方回复时间")

    class Meta:
        """通过数据库约束保护类别及回复字段的原子一致性。"""

        db_table = "health_feedback"
        verbose_name = "用户反馈"
        verbose_name_plural = verbose_name
        indexes: ClassVar[list[models.Index]] = [
            models.Index(fields=["user", "channel", "-created_at", "-id"], name="health_feedback_owner_idx"),
            models.Index(fields=["-created_at", "-id"], name="health_feedback_time_idx"),
            models.Index(fields=["channel", "-created_at", "-id"], name="health_feedback_channel_idx"),
        ]
        constraints: ClassVar[list[models.BaseConstraint]] = [
            models.CheckConstraint(
                condition=models.Q(category__in=["problem", "suggestion", "other"]),
                name="health_feedback_category_valid",
            ),
            models.CheckConstraint(
                condition=(
                    models.Q(reply_content__isnull=True, replied_by__isnull=True, replied_at__isnull=True)
                    | models.Q(
                        reply_content__isnull=False, replied_by__isnull=False,
                        replied_at__isnull=False, reply_content__regex="[^\\t\\n\\v\\f\\r\\x1c-\\x1f \\x85\\xa0\\u1680\\u2000-\\u200a\\u2028\\u2029\\u202f\\u205f\\u3000]",
                    )
                ),
                name="health_feedback_reply_valid",
            ),
        ]
