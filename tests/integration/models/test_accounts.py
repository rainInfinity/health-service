"""验证全局账号约束及新增字段对历史身份数据的兼容迁移。"""

import pytest
from django.contrib.auth import get_user_model
from django.db import IntegrityError, transaction
from django.utils import timezone


@pytest.mark.django_db
def test_django_uses_custom_user_and_hashes_password():
    user_model = get_user_model()
    assert user_model._meta.db_table == "health_user"

    user = user_model.objects.create_user(
        username="hashed-password-user",
        password="correct-horse-battery-staple",
    )

    assert user.check_password("correct-horse-battery-staple")
    assert user.password != "correct-horse-battery-staple"


@pytest.mark.django_db
def test_multiple_users_can_have_no_phone():
    user_model = get_user_model()

    first = user_model.objects.create_user(username="no-phone-one", password="secret")
    second = user_model.objects.create_user(username="no-phone-two", password="secret")

    assert first.phone is None
    assert second.phone is None
    assert first.pk != second.pk


@pytest.mark.django_db
def test_soft_deleted_user_keeps_phone_reserved():
    user_model = get_user_model()
    user = user_model.objects.create_user(
        username="soft-deleted-owner",
        password="secret",
        phone="+8613800000000",
    )
    user.is_active = False
    user.deleted_at = timezone.now()
    user.save(update_fields={"is_active", "deleted_at"})

    with pytest.raises(IntegrityError), transaction.atomic():
        user_model.objects.create_user(
            username="replacement-owner",
            password="secret",
            phone="+8613800000000",
        )


@pytest.mark.django_db
def test_audit_timestamps_and_optional_actor_snapshot():
    user_model = get_user_model()
    before_create = timezone.now()
    user = user_model.objects.create_user(
        username="audited-user",
        password="secret",
        created_by="system:test",
    )
    after_create = timezone.now()

    assert before_create <= user.created_at <= after_create
    assert user.created_at == user.updated_at
    assert user.created_by == "system:test"
    assert user.updated_by is None

    created_at = user.created_at
    user.updated_by = "user:42"
    user.save(update_fields={"updated_by"})
    user.refresh_from_db()

    assert user.created_at == created_at
    assert user.updated_by == "user:42"
    assert user.updated_at >= user.created_at


@pytest.mark.django_db
def test_auth_version_is_nonnegative_and_avatar_is_optional():
    """数据库拒绝负认证版本，新增账号默认没有头像。"""
    user = get_user_model().objects.create_user(username="version-default", password="secret")
    assert user.auth_version == 0
    assert user.avatar_storage_key is None
    with pytest.raises(IntegrityError), transaction.atomic():
        get_user_model().objects.filter(pk=user.pk).update(auth_version=-1)
    user.refresh_from_db()
    assert user.auth_version == 0


@pytest.mark.django_db(transaction=True)
def test_account_settings_migration_preserves_legacy_identity():
    """迁移保留历史账号主键、凭据和来源，且不臆造头像或认证版本。"""
    from django.db import connection
    from django.db.migrations.executor import MigrationExecutor

    previous = ("health_service", "0012_task_face_measurement")
    executor = MigrationExecutor(connection)
    latest = executor.loader.graph.leaf_nodes()
    try:
        executor.migrate([previous])
        old_apps = executor.loader.project_state([previous]).apps
        now = timezone.now()
        channel = old_apps.get_model("health_service", "Channel").objects.create(
            label="wxapp", created_at=now, updated_at=now
        )
        old = old_apps.get_model("health_service", "User").objects.create(
            username="settings-legacy",
            password="legacy-hash-retained",
            registration_channel_id=channel.pk,
            created_at=now,
            updated_at=now,
        )
        executor = MigrationExecutor(connection)
        executor.migrate(latest)
        migrated = executor.loader.project_state(latest).apps.get_model(
            "health_service", "User"
        ).objects.get(pk=old.pk)
        assert migrated.username == old.username
        assert migrated.password == old.password
        assert migrated.registration_channel_id == channel.pk
        assert migrated.auth_version == 0
        assert migrated.avatar_storage_key is None
    finally:
        MigrationExecutor(connection).migrate(latest)
