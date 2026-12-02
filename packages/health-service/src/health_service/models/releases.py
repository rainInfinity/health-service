"""保存 Android 原生归档 APK 发布记录与官网静态站点部署审计记录。"""

from typing import ClassVar

from django.conf import settings
from django.db import models

from .base import AuditModel


class AndroidRelease(AuditModel):
    """记录每次已落盘的 Android 归档 APK 版本及发布者。"""

    version = models.CharField(
        max_length=32,
        unique=True,
        db_comment="语义版本号，全局唯一",
    )
    version_code = models.PositiveIntegerField(
        unique=True,
        db_comment="Android 内部版本码，全局唯一且严格递增",
    )
    package_id = models.PositiveBigIntegerField(
        db_comment="Pushy 原生基准 packageId，严格为正整数",
    )
    file_name = models.CharField(
        max_length=64,
        unique=True,
        db_comment="正式落盘文件名，格式 xinmu-<version>.apk",
    )
    size_bytes = models.PositiveBigIntegerField(
        db_comment="APK 实际字节数，单位字节且严格大于零",
    )
    sha256 = models.CharField(
        max_length=64,
        db_comment="APK 实算 SHA-256，64 位小写十六进制",
    )
    notes = models.JSONField(
        default=list,
        db_comment="规范化后的更新日志条目数组",
    )
    released_at = models.DateTimeField(
        db_comment="服务端发布时间",
    )
    published_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.PROTECT,
        related_name="published_android_releases",
        db_comment="发布管理账号，禁止物理删除被引用的发布者",
    )

    class Meta:
        """通过唯一与检查约束保证版本号、版本码与摘要合法性。"""

        db_table = "health_android_release"
        verbose_name = "Android 发布记录"
        verbose_name_plural = verbose_name
        constraints: ClassVar[list[models.BaseConstraint]] = [
            models.CheckConstraint(
                condition=models.Q(version__regex=r"^[0-9A-Za-z._-]{1,32}$"),
                name="health_android_release_version_valid",
            ),
            models.CheckConstraint(
                condition=models.Q(version_code__gt=0),
                name="health_android_release_version_code_gt_0",
            ),
            models.CheckConstraint(
                condition=models.Q(package_id__gt=0),
                name="health_android_release_package_id_gt_0",
            ),
            models.CheckConstraint(
                condition=models.Q(size_bytes__gt=0),
                name="health_android_release_size_bytes_gt_0",
            ),
            models.CheckConstraint(
                condition=models.Q(sha256__regex=r"^[0-9a-f]{64}$"),
                name="health_android_release_sha256_valid",
            ),
        ]


class WebsiteDeployment(AuditModel):
    """记录每次官网静态构建包的原子切换审计信息。"""

    release_dir = models.CharField(
        max_length=64,
        unique=True,
        db_comment="官网版本目录名，格式 <YYYYMMDD-HHMMSS>-<shortId>",
    )
    file_count = models.PositiveIntegerField(
        db_comment="本次部署包含的有效静态文件数，严格大于零",
    )
    deployed_at = models.DateTimeField(
        db_comment="服务端部署时间",
    )
    published_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.PROTECT,
        related_name="website_deployments",
        db_comment="部署管理账号，禁止物理删除被引用的发布者",
    )

    class Meta:
        """通过唯一与检查约束保证版本目录名非空且文件数大于零。"""

        db_table = "health_website_deployment"
        verbose_name = "官网部署记录"
        verbose_name_plural = verbose_name
        constraints: ClassVar[list[models.BaseConstraint]] = [
            models.CheckConstraint(
                condition=~models.Q(release_dir=""),
                name="health_website_deployment_release_dir_nonempty",
            ),
            models.CheckConstraint(
                condition=models.Q(file_count__gt=0),
                name="health_website_deployment_file_count_gt_0",
            ),
        ]
