"""验证本人凭据维护、跨渠道撤销以及真实认证调用方的版本边界。"""

from unittest.mock import patch

import pytest
from django.contrib.auth import get_user_model
from django.test import Client
from health_service.infrastructure.auth.tokens import issue_token_pair
from health_service.models import Profile
from ninja_jwt.tokens import AccessToken, RefreshToken
from redis.exceptions import ConnectionError

from tests.integration.account_settings_support import NEW_PASSWORD, PASSWORD

pytestmark = pytest.mark.django_db(transaction=True)
pytest_plugins = ["tests.integration.account_settings_support"]


def _client(user, channel="android-cn"):
    """创建带真实签发 Access 的当前渠道 HTTP 客户端。"""
    pair = issue_token_pair(user, channel)
    return Client(HTTP_AUTHORIZATION=f"Bearer {pair.access_token}"), pair


def _change(client, action, payload, channel="android-cn"):
    """调用本人改密或改名入口，不替换鉴权与应用逻辑。"""
    method = client.post if action == "password" else client.patch
    return method(f"/api/v1/{channel}/users/me/{action}", payload, content_type="application/json")


@pytest.mark.parametrize("action", ["password", "username"])
def test_actual_credential_change_revokes_all_channels_and_releases_only_username(account_user, action):
    """实际修改撤销普通及管理全部旧凭证，不改变用户主键或既有业务归属。"""
    user = account_user
    old_name = user.username
    profile_id = Profile.objects.get(user=user).pk
    channels = ("android-cn", "wxapp", "manager")
    pairs = {channel: issue_token_pair(user, channel) for channel in channels}
    other = get_user_model().objects.create_user(username=f"other-{user.pk}", password=PASSWORD)
    other_client, _ = _client(other)
    client = Client(HTTP_AUTHORIZATION=f"Bearer {pairs['android-cn'].access_token}")
    payload = {"currentPassword": PASSWORD}
    if action == "password":
        payload["newPassword"] = NEW_PASSWORD
    else:
        payload["username"] = f"renamed-{user.pk}"
    response = _change(client, action, payload)
    assert response.status_code == 200
    if action == "password":
        assert response.json()["data"] is None
    else:
        assert response.json()["data"] == {"userId": user.pk, "username": payload["username"]}
    user.refresh_from_db()
    assert user.auth_version == 1
    assert Profile.objects.get(user=user).pk == profile_id
    assert user.registration_channel.label == "android-cn"
    for channel, pair in pairs.items():
        protected = "/api/v1/manager/models/1/versions" if channel == "manager" else f"/api/v1/{channel}/users/me"
        old = Client(HTTP_AUTHORIZATION=f"Bearer {pair.access_token}")
        assert old.get(protected).status_code == 401
        for endpoint in ("refresh", "logout"):
            denied = old.post(
                f"/api/v1/{channel}/auth/{endpoint}",
                {"refreshToken": pair.refresh_token}, content_type="application/json",
            )
            assert denied.status_code == 401
            assert denied.json()["code"] == "INVALID_TOKEN"
    for path in ("users/me/profile", "tasks"):
        assert client.get(f"/api/v1/android-cn/{path}").status_code == 401
    assert other_client.get("/api/v1/android-cn/users/me").status_code == 200
    new_password = NEW_PASSWORD if action == "password" else PASSWORD
    logged_in = Client().post(
        "/api/v1/android-cn/auth/login",
        {"username": user.username, "password": new_password}, content_type="application/json",
    )
    assert logged_in.status_code == 200
    assert AccessToken(logged_in.json()["data"]["accessToken"])["authVersion"] == 1
    if action == "password":
        assert not user.check_password(PASSWORD)
        assert user.password != NEW_PASSWORD
        rejected = Client().post(
            "/api/v1/android-cn/auth/login",
            {"username": old_name, "password": PASSWORD}, content_type="application/json",
        )
        assert rejected.status_code == 401
    else:
        replacement = Client().post(
            "/api/v1/wxapp/auth/register",
            {"username": old_name, "password": PASSWORD}, content_type="application/json",
        )
        assert replacement.status_code == 201
        assert replacement.json()["data"]["userId"] != user.pk


@pytest.mark.parametrize(
    ("action", "body", "status", "code"),
    [
        ("password", {"currentPassword": "wrong", "newPassword": NEW_PASSWORD}, 401, "INVALID_CREDENTIALS"),
        ("password", {"currentPassword": PASSWORD, "newPassword": "x"}, 422, "INVALID_INPUT"),
        ("password", {"currentPassword": PASSWORD, "newPassword": PASSWORD}, 422, "INVALID_INPUT"),
        ("username", {"currentPassword": "wrong", "username": "valid-target"}, 401, "INVALID_CREDENTIALS"),
        ("username", {"currentPassword": PASSWORD, "username": "invalid name"}, 422, "INVALID_INPUT"),
        ("username", {"currentPassword": PASSWORD, "username": "valid", "userId": 123}, 422, "INVALID_INPUT"),
    ],
)
def test_invalid_changes_preserve_credentials_and_active_session(account_user, action, body, status, code):
    """非法输入、当前密码错误和弱密码不改变凭据、版本或当前登录。"""
    client, _ = _client(account_user)
    snapshot = (account_user.username, account_user.password, account_user.auth_version)
    response = _change(client, action, body)
    assert response.status_code == status
    assert response.json()["code"] == code
    assert response.json()["data"] is None
    account_user.refresh_from_db()
    assert (account_user.username, account_user.password, account_user.auth_version) == snapshot
    assert client.get("/api/v1/android-cn/users/me").status_code == 200


def test_noop_username_does_not_touch_audit_or_invalidate_session(account_user):
    """规范化后同名只验证密码，不保存、递增版本或强制退出。"""
    client, _ = _client(account_user)
    before = account_user.updated_at
    response = _change(client, "username", {"currentPassword": PASSWORD, "username": "ｓ" + account_user.username[1:]})
    assert response.status_code == 200
    account_user.refresh_from_db()
    assert account_user.updated_at == before
    assert account_user.auth_version == 0
    assert client.get("/api/v1/android-cn/users/me").status_code == 200


def test_password_and_username_share_budget_across_channels(account_user, settings):
    """成功的同名请求和错误密码请求消耗同一跨渠道预算。"""
    settings.ACCOUNT_CHANGE_ATTEMPT_LIMIT = 2
    android, _ = _client(account_user)
    wxapp, _ = _client(account_user, "wxapp")
    first = _change(android, "username", {"currentPassword": PASSWORD, "username": account_user.username})
    second = _change(wxapp, "password", {"currentPassword": "wrong", "newPassword": NEW_PASSWORD}, "wxapp")
    last = _change(android, "password", {"currentPassword": PASSWORD, "newPassword": NEW_PASSWORD})
    assert [first.status_code, second.status_code, last.status_code] == [200, 401, 429]
    assert last.json()["code"] == "RATE_LIMITED"
    account_user.refresh_from_db()
    assert account_user.check_password(PASSWORD)
    assert account_user.auth_version == 0


def test_redis_failure_returns_safe_error_without_changing_password(account_user):
    """Redis 失败不执行凭据修改，响应不泄露服务地址或密码。"""
    client, _ = _client(account_user)
    with patch(
        "health_service.infrastructure.auth.account_changes.Redis.from_url",
        side_effect=ConnectionError("REDIS-CREDENTIAL-SENTINEL"),
    ):
        response = _change(client, "password", {"currentPassword": PASSWORD, "newPassword": NEW_PASSWORD})
    assert response.status_code == 500
    assert response.json()["code"] == "INTERNAL_ERROR"
    assert response.json()["data"] is None
    assert "REDIS-CREDENTIAL-SENTINEL" not in response.content.decode()
    account_user.refresh_from_db()
    assert account_user.check_password(PASSWORD)
    assert account_user.auth_version == 0


@pytest.mark.parametrize("version", [None, True, False, "0", -1, 1, 0.0])
@pytest.mark.parametrize("channel", ["android-cn", "manager"])
def test_access_refresh_and_logout_reject_missing_invalid_or_old_versions(account_user, version, channel):
    """签名与期限有效也不能绕过严格版本声明；管理渠道遵循相同规则。"""
    pair = issue_token_pair(account_user, channel)
    access, refresh = AccessToken(pair.access_token), RefreshToken(pair.refresh_token)
    for token in (access, refresh):
        if version is None:
            del token["authVersion"]
        else:
            token["authVersion"] = version
    protected = "/api/v1/manager/models/1/versions" if channel == "manager" else "/api/v1/android-cn/users/me"
    client = Client(HTTP_AUTHORIZATION=f"Bearer {access}")
    assert client.get(protected).status_code == 401
    for endpoint in ("refresh", "logout"):
        response = client.post(
            f"/api/v1/{channel}/auth/{endpoint}", {"refreshToken": str(refresh)}, content_type="application/json",
        )
        assert response.status_code == 401
        assert response.json()["code"] == "INVALID_TOKEN"


def test_manager_personal_changes_are_not_exposed(account_user):
    """管理权限不增加本次未开放的本人维护路径。"""
    client, _ = _client(account_user, "manager")
    response = _change(client, "password", {"currentPassword": PASSWORD, "newPassword": NEW_PASSWORD}, "manager")
    assert response.status_code == 404
    account_user.refresh_from_db()
    assert account_user.auth_version == 0


def test_occupied_username_returns_conflict_without_changing_identity(account_user):
    """明确用户名占用映射为 409，原凭据、版本、审计时间和登录态不变。"""
    occupied = get_user_model().objects.create_user(username="occupied-account-name", password=PASSWORD)
    client, _ = _client(account_user)
    before = (account_user.username, account_user.auth_version, account_user.updated_at)
    response = _change(
        client, "username", {"currentPassword": PASSWORD, "username": occupied.username}
    )
    assert response.status_code == 409
    assert response.json()["code"] == "USERNAME_EXISTS"
    account_user.refresh_from_db()
    assert (account_user.username, account_user.auth_version, account_user.updated_at) == before
    assert client.get("/api/v1/android-cn/users/me").status_code == 200
