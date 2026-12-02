"""使用真实数据库验证 AndroidRelease 与 WebsiteDeployment 的唯一、检查与保护约束。"""

import pytest
from django.contrib.auth import get_user_model
from django.db import IntegrityError, transaction
from django.db.models.deletion import ProtectedError
from django.utils import timezone
from health_service.models import AndroidRelease, WebsiteDeployment

_VALID_SHA256 = "a" * 64


@pytest.fixture
def publisher():
    """建立具备管理权限的发布者账号。"""
    return get_user_model().objects.create_user(username="release-model-manager", is_staff=True)


@pytest.mark.django_db
def test_android_release_persists_and_protects_publisher(publisher):
    """合法 Android 发布记录可持久化，且禁止物理删除被引用的发布者。"""
    now = timezone.now()
    release = AndroidRelease.objects.create(
        version="1.0.5",
        version_code=6,
        package_id=12345,
        file_name="xinmu-1.0.5.apk",
        size_bytes=1024,
        sha256=_VALID_SHA256,
        notes=["修复已知问题"],
        released_at=now,
        published_by=publisher,
        created_by=f"user:{publisher.pk}",
        updated_by=f"user:{publisher.pk}",
    )
    release.refresh_from_db()
    assert release.version == "1.0.5"
    assert release.version_code == 6
    assert release.notes == ["修复已知问题"]
    assert release.created_at == release.updated_at

    with pytest.raises(ProtectedError):
        publisher.delete()


@pytest.mark.django_db
def test_android_release_unique_constraints(publisher):
    """重复的 version、version_code 或 file_name 均被数据库唯一约束拒绝。"""
    now = timezone.now()
    AndroidRelease.objects.create(
        version="1.0.5",
        version_code=6,
        package_id=100,
        file_name="xinmu-1.0.5.apk",
        size_bytes=2048,
        sha256=_VALID_SHA256,
        notes=[],
        released_at=now,
        published_by=publisher,
    )

    duplicate_cases = [
        {"version": "1.0.5", "version_code": 7, "file_name": "xinmu-1.0.5-dup.apk"},
        {"version": "1.0.6", "version_code": 6, "file_name": "xinmu-1.0.6.apk"},
        {"version": "1.0.7", "version_code": 8, "file_name": "xinmu-1.0.5.apk"},
    ]
    for overrides in duplicate_cases:
        with pytest.raises(IntegrityError), transaction.atomic():
            AndroidRelease.objects.create(
                package_id=101,
                size_bytes=2048,
                sha256=_VALID_SHA256,
                notes=[],
                released_at=now,
                published_by=publisher,
                **overrides,
            )


@pytest.mark.django_db
@pytest.mark.parametrize(
    "overrides",
    [
        {"version": ""},
        {"version": "1.0.5/bad"},
        {"version_code": 0},
        {"package_id": 0},
        {"size_bytes": 0},
        {"sha256": "A" * 64},
        {"sha256": "a" * 63},
        {"sha256": "g" * 64},
    ],
)
def test_android_release_check_constraints(publisher, overrides):
    """绕过应用层直接写库仍拒绝零值与非法版本号或摘要。"""
    payload = {
        "version": "1.0.5",
        "version_code": 6,
        "package_id": 100,
        "file_name": "xinmu-1.0.5.apk",
        "size_bytes": 1024,
        "sha256": _VALID_SHA256,
        "notes": [],
        "released_at": timezone.now(),
        "published_by": publisher,
        **overrides,
    }
    with pytest.raises(IntegrityError), transaction.atomic():
        AndroidRelease.objects.create(**payload)
    assert not AndroidRelease.objects.exists()


@pytest.mark.django_db
def test_website_deployment_constraints_and_publisher_protection(publisher):
    """官网部署记录要求目录名唯一非空、文件数大于零，并保护发布者账号。"""
    now = timezone.now()
    deployment = WebsiteDeployment.objects.create(
        release_dir="20261201-193000-abcdef",
        file_count=12,
        deployed_at=now,
        published_by=publisher,
    )
    deployment.refresh_from_db()
    assert deployment.file_count == 12

    with pytest.raises(ProtectedError):
        publisher.delete()

    with pytest.raises(IntegrityError), transaction.atomic():
        WebsiteDeployment.objects.create(
            release_dir="20261201-193000-abcdef",
            file_count=5,
            deployed_at=now,
            published_by=publisher,
        )

    for bad_fields in [{"release_dir": ""}, {"file_count": 0}]:
        payload = {
            "release_dir": "20261201-193001-123456",
            "file_count": 3,
            "deployed_at": now,
            "published_by": publisher,
            **bad_fields,
        }
        with pytest.raises(IntegrityError), transaction.atomic():
            WebsiteDeployment.objects.create(**payload)
