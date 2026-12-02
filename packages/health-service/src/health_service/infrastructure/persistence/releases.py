"""实现官网部署与 Android 发布记录的 ORM 访问与事务级咨询锁。"""

from datetime import datetime

from django.db import connection
from django.db.models import Max

from health_service.models import AndroidRelease, WebsiteDeployment
from health_service.schemas.internal.releases import (
    AndroidReleaseData,
    AndroidReleasePageData,
    ReleasePublisherData,
    WebsiteDeploymentData,
)

# 官网部署与 Android 发布各自使用独立的固定 64 位整型 PostgreSQL 咨询锁键
WEBSITE_DEPLOY_LOCK_KEY = 6288504691032346700
ANDROID_RELEASE_LOCK_KEY = 4705773131259923539


def acquire_release_advisory_lock(lock_key: int) -> None:
    """在当前数据库事务内获取 PostgreSQL 事务级咨询锁，仅串行化同类型发布写入。"""
    with connection.cursor() as cursor:
        cursor.execute("SELECT pg_advisory_xact_lock(%s)", [lock_key])


def create_website_deployment(
    *,
    release_dir: str,
    file_count: int,
    deployed_at: datetime,
    publisher_id: int,
) -> WebsiteDeploymentData:
    """持久化官网部署记录并返回已求值投影。"""
    actor = f"user:{publisher_id}"
    record = WebsiteDeployment.objects.create(
        release_dir=release_dir,
        file_count=file_count,
        deployed_at=deployed_at,
        published_by_id=publisher_id,
        created_by=actor,
        updated_by=actor,
    )
    loaded = WebsiteDeployment.objects.select_related("published_by").get(pk=record.pk)
    return _website_deployment_data(loaded)


def android_release_version_exists(*, version: str) -> bool:
    """检查指定版本号是否已发布。"""
    return AndroidRelease.objects.filter(version=version).exists()


def read_max_android_version_code() -> int | None:
    """查询当前已发布 Android 记录的最大 versionCode，空表返回 None。"""
    return AndroidRelease.objects.aggregate(max_code=Max("version_code"))["max_code"]


def create_android_release(
    *,
    version: str,
    version_code: int,
    package_id: int,
    file_name: str,
    size_bytes: int,
    sha256: str,
    notes: list[str],
    released_at: datetime,
    publisher_id: int,
) -> AndroidReleaseData:
    """持久化 Android 发布记录并返回已求值投影。"""
    actor = f"user:{publisher_id}"
    record = AndroidRelease.objects.create(
        version=version,
        version_code=version_code,
        package_id=package_id,
        file_name=file_name,
        size_bytes=size_bytes,
        sha256=sha256,
        notes=notes,
        released_at=released_at,
        published_by_id=publisher_id,
        created_by=actor,
        updated_by=actor,
    )
    loaded = AndroidRelease.objects.select_related("published_by").get(pk=record.pk)
    return _android_release_data(loaded)


def list_android_releases(*, offset: int, limit: int) -> AndroidReleasePageData:
    """按 id 倒序分页查询 Android 发布历史，不触发额外懒加载。"""
    rows = AndroidRelease.objects.select_related("published_by")
    total = rows.count()
    items = [_android_release_data(row) for row in rows.order_by("-id")[offset : offset + limit]]
    return AndroidReleasePageData(items=items, total=total, offset=offset, limit=limit)


def _website_deployment_data(record: WebsiteDeployment) -> WebsiteDeploymentData:
    """将已加载发布者的官网部署模型转换为内部数据对象。"""
    return WebsiteDeploymentData(
        deployment_id=record.pk,
        release_dir=record.release_dir,
        file_count=record.file_count,
        deployed_at=record.deployed_at,
        published_by=ReleasePublisherData(
            user_id=record.published_by_id,
            username=record.published_by.username,
        ),
    )


def _android_release_data(record: AndroidRelease) -> AndroidReleaseData:
    """将已加载发布者的 Android 发布模型转换为内部数据对象。"""
    return AndroidReleaseData(
        release_id=record.pk,
        version=record.version,
        version_code=record.version_code,
        size_bytes=record.size_bytes,
        sha256=record.sha256,
        package_id=record.package_id,
        file_name=record.file_name,
        apk_url=f"/releases/android/{record.file_name}",
        released_at=record.released_at,
        notes=list(record.notes),
        published_by=ReleasePublisherData(
            user_id=record.published_by_id,
            username=record.published_by.username,
        ),
    )
