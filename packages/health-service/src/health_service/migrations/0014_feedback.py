"""新增用户反馈及单次官方回复，不修改既有业务数据。"""

from typing import ClassVar

import django.db.models.deletion
from django.conf import settings
from django.db import migrations, models


class Migration(migrations.Migration):
    """建立反馈归属、稳定分页索引和回复成组约束。"""

    dependencies: ClassVar[list] = [("health_service", "0013_account_settings")]
    operations: ClassVar[list] = [
        migrations.CreateModel(
            name="Feedback",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
                ("created_at", models.DateTimeField(editable=False, db_comment="创建时间")),
                ("updated_at", models.DateTimeField(db_comment="最近修改时间")),
                ("created_by", models.CharField(max_length=64, null=True, blank=True, db_comment="创建操作人稳定标识快照")),
                ("updated_by", models.CharField(max_length=64, null=True, blank=True, db_comment="修改操作人稳定标识快照")),
                ("category", models.CharField(max_length=16, choices=[("problem", "问题"), ("suggestion", "建议"), ("other", "其他")], db_comment="反馈类别")),
                ("content", models.TextField(db_comment="去除首尾空白的反馈正文")),
                ("contact", models.CharField(max_length=200, null=True, blank=True, db_comment="用户自报联系方式")),
                ("app_version", models.CharField(max_length=64, null=True, blank=True, db_comment="提交时应用版本")),
                ("reply_content", models.TextField(null=True, blank=True, db_comment="单次官方回复正文")),
                ("replied_at", models.DateTimeField(null=True, blank=True, db_comment="官方回复时间")),
                ("user", models.ForeignKey(to=settings.AUTH_USER_MODEL, on_delete=django.db.models.deletion.PROTECT, related_name="feedbacks", db_comment="提交反馈的账号")),
                ("channel", models.ForeignKey(to="health_service.channel", on_delete=django.db.models.deletion.PROTECT, related_name="feedbacks", db_comment="反馈提交渠道")),
                ("replied_by", models.ForeignKey(to=settings.AUTH_USER_MODEL, on_delete=django.db.models.deletion.PROTECT, null=True, blank=True, related_name="replied_feedbacks", db_comment="回复管理账号，仅供内部追溯")),
            ],
            options={
                "db_table": "health_feedback",
                "verbose_name": "用户反馈",
                "verbose_name_plural": "用户反馈",
                "indexes": [
                    models.Index(fields=["user", "channel", "-created_at", "-id"], name="health_feedback_owner_idx"),
                    models.Index(fields=["-created_at", "-id"], name="health_feedback_time_idx"),
                    models.Index(fields=["channel", "-created_at", "-id"], name="health_feedback_channel_idx"),
                ],
                "constraints": [
                    models.CheckConstraint(condition=models.Q(category__in=["problem", "suggestion", "other"]), name="health_feedback_category_valid"),
                    models.CheckConstraint(
                        condition=(
                            models.Q(reply_content__isnull=True, replied_by__isnull=True, replied_at__isnull=True)
                            | models.Q(reply_content__isnull=False, replied_by__isnull=False, replied_at__isnull=False, reply_content__regex="[^\\t\\n\\v\\f\\r\\x1c-\\x1f \\x85\\xa0\\u1680\\u2000-\\u200a\\u2028\\u2029\\u202f\\u205f\\u3000]")
                        ),
                        name="health_feedback_reply_valid",
                    ),
                ],
            },
        ),
    ]
