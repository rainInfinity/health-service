"""定义全局账号、凭据版本和私有头像引用。"""

from django.contrib.auth.models import AbstractUser
from django.db import models

from .base import AuditModel


class User(AuditModel, AbstractUser):
    """保存不可变用户身份及跨渠道共用的账号信息。"""

    auth_version = models.PositiveBigIntegerField(
        default=0,
        db_comment="认证版本；实际修改凭据时递增，使此前所有渠道令牌失效",
    )
    avatar_storage_key = models.CharField(
        max_length=255,
        null=True,
        blank=True,
        db_comment="私有头像相对存储键；为空表示未设置头像，不属于健康资料",
    )

    phone = models.CharField(
        max_length=32,
        unique=True,
        null=True,
        blank=True,
        db_comment="手机号；逻辑删除后仍占用",
    )
    registration_channel = models.ForeignKey(
        "health_service.Channel",
        on_delete=models.PROTECT,
        related_name="registered_users",
        null=True,
        blank=True,
        db_comment="账号首次注册来源渠道；历史来源未知时为空",
    )
    deleted_at = models.DateTimeField(
        null=True,
        blank=True,
        db_comment="逻辑删除时间",
    )

    class Meta:
        db_table = "health_user"
        verbose_name = "用户"
        verbose_name_plural = verbose_name
