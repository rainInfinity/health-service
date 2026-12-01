"""验证账号注册事务及 PostgreSQL 唯一约束行为。"""

from concurrent.futures import ThreadPoolExecutor
from threading import Barrier, Event

import pytest
from django.contrib.auth import get_user_model
from django.db import IntegrityError, close_old_connections, connection, connections, transaction
from django.db.migrations.executor import MigrationExecutor
from django.utils import timezone
from health_service.application.accounts import (
    UsernameAlreadyExists,
    change_password,
    change_username,
    login_user,
    refresh_user_tokens,
    register_user,
)
from health_service.application.exceptions import InvalidCredentials, InvalidRefreshToken
from health_service.infrastructure.auth.tokens import issue_token_pair
from health_service.models import Channel, Profile
from ninja_jwt.exceptions import InvalidToken

from tests.integration.account_settings_support import NEW_PASSWORD, PASSWORD

pytest_plugins = ["tests.integration.account_settings_support"]


@pytest.mark.django_db(transaction=True)
def test_registration_rolls_back_account_when_profile_insert_fails():
    """用真实 PostgreSQL 触发器验证资料创建失败会回滚账号。"""
    channel = "android-cn"
    username = "registration-profile-failure"
    with connection.cursor() as cursor:
        cursor.execute("DROP TRIGGER IF EXISTS health_service_test_fail_profile ON health_profile")
        cursor.execute("DROP FUNCTION IF EXISTS health_service_test_fail_profile_insert()")
        cursor.execute(
            """
            CREATE FUNCTION health_service_test_fail_profile_insert() RETURNS trigger AS $$
            BEGIN
                RAISE EXCEPTION 'forced profile insert failure' USING ERRCODE = '23514';
            END;
            $$ LANGUAGE plpgsql
            """
        )
        cursor.execute(
            """
            CREATE TRIGGER health_service_test_fail_profile
            BEFORE INSERT ON health_profile
            FOR EACH ROW EXECUTE FUNCTION health_service_test_fail_profile_insert()
            """
        )

    try:
        with pytest.raises(IntegrityError):
            register_user(
                username=username,
                password="Violet-forest-549!strong",
                channel=channel,
            )
    finally:
        with connection.cursor() as cursor:
            cursor.execute(
                "DROP TRIGGER IF EXISTS health_service_test_fail_profile ON health_profile"
            )
            cursor.execute("DROP FUNCTION IF EXISTS health_service_test_fail_profile_insert()")

    assert not get_user_model().objects.filter(username=username).exists()
    assert not Profile.objects.filter(user__username=username).exists()
    assert not Channel.objects.filter(label=channel).exists()


@pytest.mark.django_db(transaction=True)
def test_non_username_integrity_failure_is_not_reported_as_duplicate_username():
    """用非用户名检查约束验证数据库故障不会伪装成用户名冲突。"""
    username = "registration-non-username-failure"
    constraint_name = "health_user_test_reject_registration"
    with connection.cursor() as cursor:
        cursor.execute(f"ALTER TABLE health_user DROP CONSTRAINT IF EXISTS {constraint_name}")
        cursor.execute(
            f"ALTER TABLE health_user ADD CONSTRAINT {constraint_name} "
            f"CHECK (username <> '{username}')"
        )

    try:
        with pytest.raises(IntegrityError):
            register_user(
                username=username,
                password="Violet-forest-549!strong",
                channel="android-intl",
            )
    finally:
        with connection.cursor() as cursor:
            cursor.execute(f"ALTER TABLE health_user DROP CONSTRAINT IF EXISTS {constraint_name}")

    assert not get_user_model().objects.filter(username=username).exists()
    assert not Profile.objects.filter(user__username=username).exists()


@pytest.mark.django_db(transaction=True)
def test_concurrent_duplicate_registration_commits_one_account_and_profile():
    """用两个 PostgreSQL 连接竞争用户名，验证唯一约束只允许一份提交。"""
    username = "concurrent-duplicate-registration"
    password = "Violet-forest-549!strong"
    barrier = Barrier(2)

    def register_concurrently() -> str:
        """在独立数据库连接中尝试注册同一用户名。"""
        close_old_connections()
        try:
            barrier.wait(timeout=10)
            try:
                register_user(
                    username=username,
                    password=password,
                    channel="android-cn",
                )
            except UsernameAlreadyExists:
                return "conflict"
            return "created"
        finally:
            connections.close_all()

    with ThreadPoolExecutor(max_workers=2) as executor:
        outcomes = list(executor.map(lambda _: register_concurrently(), range(2)))

    assert sorted(outcomes) == ["conflict", "created"]
    user = get_user_model().objects.get(username=username)
    assert Profile.objects.filter(user_id=user.pk).count() == 1


@pytest.mark.django_db(transaction=True)
def test_registration_channel_migration_preserves_legacy_account():
    """验证新增可空关系保留历史账号数据并将未知来源置空。"""
    previous = ("health_service", "0008_task_attempt_count_task_execution_token_and_more")
    executor = MigrationExecutor(connection)
    latest = executor.loader.graph.leaf_nodes()

    try:
        executor.migrate([previous])
        old_apps = executor.loader.project_state([previous]).apps
        old_user_model = old_apps.get_model("health_service", "User")
        now = timezone.now()
        legacy_user = old_user_model.objects.create(
            username="registration-migration-legacy",
            password="not-a-real-hash",
            phone=None,
            is_staff=False,
            is_superuser=False,
            created_at=now,
            updated_at=now,
        )

        executor = MigrationExecutor(connection)
        executor.migrate(latest)
        current_apps = executor.loader.project_state(latest).apps
        migrated_user = current_apps.get_model("health_service", "User").objects.get(
            pk=legacy_user.pk
        )

        assert migrated_user.username == "registration-migration-legacy"
        assert migrated_user.password == "not-a-real-hash"
        assert migrated_user.registration_channel_id is None
    finally:
        MigrationExecutor(connection).migrate(latest)


@pytest.mark.django_db(transaction=True)
@pytest.mark.parametrize("operation", ["login", "refresh"])
def test_waiting_login_or_refresh_cannot_obtain_new_version_with_old_credentials(
    account_user, operation
):
    """让认证等待账号行锁，改密先提交后旧密码或旧 Refresh 必须被拒绝。"""
    pair = issue_token_pair(account_user, "android-cn")
    waiting = Event()

    def authenticate_waiter():
        """用独立连接进入真实认证，并在请求用户行锁时通知主线程。"""
        close_old_connections()

        def observe(execute, sql, params, many, context):
            """只观测行锁提交时机，不替换数据库操作或认证结果。"""
            if "health_user" in sql and "FOR UPDATE" in sql:
                waiting.set()
            return execute(sql, params, many, context)

        try:
            with connections["default"].execute_wrapper(observe):
                if operation == "login":
                    return login_user(username=account_user.username, password=PASSWORD, channel="android-cn")
                return refresh_user_tokens(raw_token=pair.refresh_token, channel="android-cn")
        finally:
            connections.close_all()

    expected_error = InvalidCredentials if operation == "login" else InvalidRefreshToken
    with ThreadPoolExecutor(max_workers=1) as pool:
        with transaction.atomic():
            get_user_model().objects.select_for_update().get(pk=account_user.pk)
            result = pool.submit(authenticate_waiter)
            assert waiting.wait(timeout=5)
            change_password(
                user_id=account_user.pk, auth_version=0,
                current_password=PASSWORD, new_password=NEW_PASSWORD,
            )
        with pytest.raises(expected_error):
            result.result(timeout=5)
    account_user.refresh_from_db()
    assert account_user.auth_version == 1
    assert account_user.check_password(NEW_PASSWORD)


@pytest.mark.django_db(transaction=True)
def test_two_old_access_versions_cannot_both_change_credentials(account_user):
    """两个旧版本通过入口鉴权后，在锁内仍最多一个能实际修改用户名。"""
    barrier = Barrier(2)

    def change(index):
        """在独立连接竞争同一账号行，完整执行当前密码及版本检查。"""
        close_old_connections()
        try:
            barrier.wait(timeout=5)
            try:
                result = change_username(
                    user_id=account_user.pk, auth_version=0, current_password=PASSWORD,
                    username=f"parallel-change-{account_user.pk}-{index}",
                )
                return result.username
            except InvalidToken:
                return "invalid"
        finally:
            connections.close_all()

    with ThreadPoolExecutor(max_workers=2) as pool:
        outcomes = list(pool.map(change, range(2)))
    assert outcomes.count("invalid") == 1
    account_user.refresh_from_db()
    assert account_user.auth_version == 1
    assert account_user.username in outcomes


@pytest.mark.django_db(transaction=True)
def test_registration_and_rename_compete_on_the_same_unique_constraint(account_user):
    """注册和改名竞争同一个名字时只有一个成功，原用户资料始终不换归属。"""
    target = f"registration-rename-{account_user.pk}"
    original = account_user.username
    profile_id = Profile.objects.get(user=account_user).pk
    barrier = Barrier(2)

    def compete(operation):
        """独立数据库连接同时申请相同的规范化用户名。"""
        close_old_connections()
        try:
            barrier.wait(timeout=5)
            try:
                if operation == "register":
                    register_user(username=target, password=PASSWORD, channel="wxapp")
                else:
                    change_username(
                        user_id=account_user.pk, auth_version=0,
                        current_password=PASSWORD, username=target,
                    )
            except UsernameAlreadyExists:
                return "conflict"
            return operation
        finally:
            connections.close_all()

    with ThreadPoolExecutor(max_workers=2) as pool:
        outcomes = list(pool.map(compete, ["register", "rename"]))
    assert outcomes.count("conflict") == 1
    assert get_user_model().objects.filter(username=target).count() == 1
    account_user.refresh_from_db()
    assert Profile.objects.get(user=account_user).pk == profile_id
    if "rename" in outcomes:
        assert account_user.username == target
        assert account_user.auth_version == 1
    else:
        assert account_user.username == original
        assert account_user.auth_version == 0


@pytest.mark.django_db(transaction=True)
@pytest.mark.parametrize("operation", ["password", "username"])
def test_non_username_database_failure_rolls_back_credentials_and_version(account_user, operation):
    """非用户名保存失败不能误报重名，也不能只更新密码或只撤销旧版本。"""
    original = (account_user.username, account_user.password, account_user.auth_version)
    name = "health_user_test_reject_credential_version"
    with connection.cursor() as cursor:
        cursor.execute(
            f"ALTER TABLE health_user ADD CONSTRAINT {name} "
            f"CHECK (id <> {account_user.pk} OR auth_version = 0)"
        )
    try:
        with pytest.raises(IntegrityError):
            if operation == "password":
                change_password(
                    user_id=account_user.pk, auth_version=0,
                    current_password=PASSWORD, new_password=NEW_PASSWORD,
                )
            else:
                change_username(
                    user_id=account_user.pk, auth_version=0,
                    current_password=PASSWORD, username=f"db-rejected-{account_user.pk}",
                )
    finally:
        with connection.cursor() as cursor:
            cursor.execute(f"ALTER TABLE health_user DROP CONSTRAINT {name}")
    account_user.refresh_from_db()
    assert (account_user.username, account_user.password, account_user.auth_version) == original
    tokens = login_user(username=account_user.username, password=PASSWORD, channel="android-cn")
    from ninja_jwt.tokens import AccessToken

    claims = AccessToken(tokens.access_token)
    assert claims["authVersion"] == 0
    assert claims["user_id"] == account_user.pk
