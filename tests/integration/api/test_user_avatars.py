"""验证本人私有头像的真实 multipart PUT、鉴权读取与全局账号归属。"""

import asyncio
import json
from datetime import timedelta
from io import BytesIO

import pytest
from asgiref.sync import sync_to_async
from django.contrib.auth import get_user_model
from django.core.files.uploadedfile import SimpleUploadedFile
from django.db import connections
from django.test import AsyncClient
from django.test.client import BOUNDARY, MULTIPART_CONTENT, encode_multipart
from PIL import Image
from ninja_jwt.tokens import AccessToken

from health_service.infrastructure.auth.tokens import issue_token_pair
from health_service.models import Profile

pytestmark = pytest.mark.django_db(transaction=True)
_CHANNELS = ("android-cn", "android-intl", "ios-cn", "ios-intl", "wxapp")


@pytest.fixture
def avatar_root(settings, tmp_path):
    """为真实 API 请求配置非公开临时头像目录。"""
    settings.AVATAR_ROOT = tmp_path / "avatars"
    settings.AVATAR_MAX_UPLOAD_BYTES = 5242880
    settings.AVATAR_MAX_PIXELS = 16000000
    return settings.AVATAR_ROOT


def _image_upload(*, color="red", name="avatar.png", format="PNG", size=(24, 12)):
    """生成可完整解码的图片，但故意发送不匹配 MIME 以验证按实际内容判断。"""
    output = BytesIO()
    Image.new("RGB", size, color).save(output, format=format)
    return SimpleUploadedFile(name, output.getvalue(), content_type="application/octet-stream")


def _headers(token):
    """只通过 Bearer 头传递凭据，不使用 URL 查询参数。"""
    return {} if token is None else {"Authorization": f"Bearer {token}"}


async def _put(client, channel, token, *, fields=None):
    """显式编码 multipart 字节，避免 Django PUT 将字典编码为字符串。"""
    fields = {"file": _image_upload()} if fields is None else fields
    return await client.put(
        f"/api/v1/{channel}/users/me/avatar",
        data=encode_multipart(BOUNDARY, fields),
        content_type=MULTIPART_CONTENT,
        headers=_headers(token),
    )


async def _body(response):
    """消费真实文件响应并关闭 FileResponse 持有的文件句柄。"""
    if not response.streaming:
        return response.content
    try:
        content = response.streaming_content
        if hasattr(content, "__aiter__"):
            return b"".join([chunk async for chunk in content])
        return b"".join(content)
    finally:
        await sync_to_async(response.close, thread_sensitive=True)()


async def _close_connections():
    """释放异步接口同步线程创建的数据库连接。"""
    await sync_to_async(connections.close_all, thread_sensitive=True)()


def test_avatar_is_shared_across_all_ordinary_channels_but_not_other_accounts(avatar_root):
    """五渠道读取同一 JPEG，其他账号不能读或删本人图，健康资料不变。"""
    user = get_user_model().objects.create_user(username="avatar-http-owner")
    other = get_user_model().objects.create_user(username="avatar-http-other")
    profile = Profile.objects.create(user=user, name="资料保持不变")
    profile_before = Profile.objects.filter(pk=profile.pk).values().get()
    pairs = {channel: issue_token_pair(user, channel) for channel in _CHANNELS}
    other_pair = issue_token_pair(other, "android-cn")

    async def exercise():
        """使用所有渠道令牌访问真实本人入口并核对渠道相关 URL。"""
        client = AsyncClient()
        try:
            before = await client.get(
                "/api/v1/android-cn/users/me", headers=_headers(pairs["android-cn"].access_token)
            )
            uploaded = await _put(
                client,
                "android-cn",
                pairs["android-cn"].access_token,
                fields={"file": _image_upload(name="../../private-client-name.png")},
            )
            reads = []
            accounts = []
            for channel, pair in pairs.items():
                image = await client.get(
                    f"/api/v1/{channel}/users/me/avatar", headers=_headers(pair.access_token)
                )
                reads.append((image, await _body(image)))
                accounts.append(await client.get(
                    f"/api/v1/{channel}/users/me", headers=_headers(pair.access_token)
                ))
            other_read = await client.get(
                "/api/v1/android-cn/users/me/avatar", headers=_headers(other_pair.access_token)
            )
            other_delete = await client.delete(
                "/api/v1/android-cn/users/me/avatar", headers=_headers(other_pair.access_token)
            )
            still_present = await client.get(
                "/api/v1/android-cn/users/me/avatar", headers=_headers(pairs["android-cn"].access_token)
            )
            still_present_body = await _body(still_present)
            removed = await client.delete(
                "/api/v1/wxapp/users/me/avatar", headers=_headers(pairs["wxapp"].access_token)
            )
            removed_again = await client.delete(
                "/api/v1/android-cn/users/me/avatar", headers=_headers(pairs["android-cn"].access_token)
            )
            after = await client.get(
                "/api/v1/android-cn/users/me", headers=_headers(pairs["android-cn"].access_token)
            )
            missing = await client.get(
                "/api/v1/wxapp/users/me/avatar", headers=_headers(pairs["wxapp"].access_token)
            )
            return (
                before, uploaded, reads, accounts, other_read, other_delete,
                still_present, still_present_body, removed, removed_again, after, missing,
            )
        finally:
            await _close_connections()

    (before, uploaded, reads, accounts, other_read, other_delete,
     still_present, still_present_body, removed, removed_again, after, missing) = asyncio.run(exercise())
    assert before.status_code == 200
    assert before.json()["data"] == {"userId": user.pk, "username": user.username, "avatarUrl": None}
    assert uploaded.status_code == 200
    assert uploaded.json()["data"] == {"avatarUrl": "/api/v1/android-cn/users/me/avatar"}
    expected_bytes = reads[0][1]
    assert b"private-client-name" not in expected_bytes
    for channel, (response, content), account in zip(_CHANNELS, reads, accounts, strict=True):
        assert response.status_code == 200
        assert response["Content-Type"] == "image/jpeg"
        assert response["Cache-Control"] == "private, no-store"
        assert response["X-Content-Type-Options"] == "nosniff"
        assert content == expected_bytes
        with Image.open(BytesIO(content)) as image:
            image.load()
            assert image.format == "JPEG"
            assert image.size == (24, 12)
            assert image.getpixel((12, 6))[0] > 240
        assert account.status_code == 200
        assert account.json()["data"]["avatarUrl"] == f"/api/v1/{channel}/users/me/avatar"
    assert other_read.status_code == 404
    assert other_read.json()["code"] == "NOT_FOUND"
    assert other_delete.status_code == 200
    assert still_present.status_code == 200
    assert still_present_body == expected_bytes
    assert removed.status_code == removed_again.status_code == 200
    assert removed.json()["data"] is removed_again.json()["data"] is None
    assert after.json()["data"]["avatarUrl"] is None
    assert missing.status_code == 404
    assert missing.json()["code"] == "NOT_FOUND"
    assert Profile.objects.filter(pk=profile.pk).values().get() == profile_before
    assert not list(avatar_root.rglob("*.jpg"))


@pytest.mark.parametrize("channel", _CHANNELS)
def test_each_ordinary_channel_can_upload_and_remove_avatar(avatar_root, channel):
    """五个普通渠道都开放相同本人头像写入口，响应不公开物理路径。"""
    user = get_user_model().objects.create_user(username=f"avatar-{channel}")
    pair = issue_token_pair(user, channel)

    async def exercise():
        """真实调用当前渠道的 multipart 和 DELETE。"""
        client = AsyncClient()
        try:
            uploaded = await _put(client, channel, pair.access_token)
            removed = await client.delete(
                f"/api/v1/{channel}/users/me/avatar", headers=_headers(pair.access_token)
            )
            return uploaded, removed
        finally:
            await _close_connections()

    uploaded, removed = asyncio.run(exercise())
    assert uploaded.status_code == removed.status_code == 200
    assert uploaded.json()["data"] == {"avatarUrl": f"/api/v1/{channel}/users/me/avatar"}
    assert str(avatar_root) not in uploaded.content.decode()
    user.refresh_from_db()
    assert user.avatar_storage_key is None
    assert not list(avatar_root.rglob("*.jpg"))


@pytest.mark.parametrize("case,status", [
    ("missing", 401), ("expired", 401), ("refresh", 401), ("wrong-channel", 403),
    ("manager", 403), ("inactive", 401), ("stale-version", 401),
])
def test_all_avatar_methods_enforce_current_ordinary_access(avatar_root, case, status):
    """文件 GET 不能因知道 URL 绕过认证，写入和删除也遵守相同边界。"""
    user = get_user_model().objects.create_user(username="avatar-http-auth", is_staff=True)
    channel = "wxapp" if case == "wrong-channel" else "manager" if case == "manager" else "android-cn"
    pair = issue_token_pair(user, channel)
    token = pair.access_token
    if case == "missing":
        token = None
    elif case == "expired":
        expired = AccessToken(token)
        expired.set_exp(lifetime=timedelta(seconds=-1))
        token = str(expired)
    elif case == "refresh":
        token = pair.refresh_token
    elif case == "inactive":
        get_user_model().objects.filter(pk=user.pk).update(is_active=False)
    elif case == "stale-version":
        get_user_model().objects.filter(pk=user.pk).update(auth_version=1)

    async def exercise():
        """对三种方法逐一发送相同的无效或越界身份。"""
        client = AsyncClient()
        try:
            return (
                await _put(client, "android-cn", token),
                await client.get("/api/v1/android-cn/users/me/avatar", headers=_headers(token)),
                await client.delete("/api/v1/android-cn/users/me/avatar", headers=_headers(token)),
            )
        finally:
            await _close_connections()

    responses = asyncio.run(exercise())
    for response in responses:
        assert response.status_code == status
        assert response.json()["code"] == ("INVALID_TOKEN" if status == 401 else "CHANNEL_FORBIDDEN")
        assert response.json()["data"] is None
    user.refresh_from_db()
    assert user.avatar_storage_key is None
    assert not list(avatar_root.rglob("*.jpg"))


def test_manager_avatar_path_is_not_a_personal_maintenance_entry(avatar_root):
    """管理身份不开放 manager 本人头像路径。"""
    user = get_user_model().objects.create_user(username="avatar-manager", is_staff=True)
    pair = issue_token_pair(user, "manager")

    async def exercise():
        """管理渠道令牌请求管理路径三种方法均拒绝。"""
        client = AsyncClient()
        try:
            return (
                await _put(client, "manager", pair.access_token),
                await client.get("/api/v1/manager/users/me/avatar", headers=_headers(pair.access_token)),
                await client.delete("/api/v1/manager/users/me/avatar", headers=_headers(pair.access_token)),
            )
        finally:
            await _close_connections()

    for response in asyncio.run(exercise()):
        assert response.status_code == 404
        assert response.json()["code"] == "NOT_FOUND"


@pytest.mark.parametrize("extra", ["userId", "user_id", "authVersion", "channel"])
def test_multipart_extra_identity_fields_are_rejected_without_mutation(avatar_root, extra):
    """multipart 额外字段与 JSON 一样严格拒绝，不能静默忽略伪造归属。"""
    user = get_user_model().objects.create_user(username="avatar-extra-owner")
    other = get_user_model().objects.create_user(username="avatar-extra-other")
    token = issue_token_pair(user, "android-cn").access_token

    async def exercise():
        """先建立有效旧头像，再尝试带额外身份字段替换。"""
        client = AsyncClient()
        try:
            before = await _put(client, "android-cn", token)
            current = await client.get("/api/v1/android-cn/users/me/avatar", headers=_headers(token))
            before_body = await _body(current)
            rejected = await _put(
                client, "android-cn", token,
                fields={"file": _image_upload(color="blue"), extra: str(other.pk)},
            )
            after = await client.get("/api/v1/android-cn/users/me/avatar", headers=_headers(token))
            return before, before_body, rejected, after, await _body(after)
        finally:
            await _close_connections()

    before, before_body, rejected, after, after_body = asyncio.run(exercise())
    assert before.status_code == after.status_code == 200
    assert rejected.status_code == 422
    assert rejected.json()["code"] == "INVALID_INPUT"
    assert before_body == after_body
    other.refresh_from_db()
    assert other.avatar_storage_key is None
    assert len(list(avatar_root.rglob("*.jpg"))) == 1


@pytest.mark.parametrize("case", ["missing-file", "two-files", "extra-file"])
def test_multipart_requires_exactly_one_file(avatar_root, case):
    """缺文件、同名重复文件和额外文件字段都不是单个 file 契约。"""
    user = get_user_model().objects.create_user(username="avatar-single-file")
    token = issue_token_pair(user, "android-cn").access_token
    fields = {}
    if case == "two-files":
        fields = {"file": [_image_upload(), _image_upload(color="blue")]}
    elif case == "extra-file":
        fields = {"file": _image_upload(), "other": _image_upload(color="blue")}

    async def exercise():
        """发送真实多部件请求而非直接调用 handler。"""
        try:
            return await _put(AsyncClient(), "android-cn", token, fields=fields)
        finally:
            await _close_connections()

    response = asyncio.run(exercise())
    assert response.status_code == 422
    assert response.json()["code"] == "INVALID_INPUT"
    user.refresh_from_db()
    assert user.avatar_storage_key is None
    assert not list(avatar_root.rglob("*.jpg"))


@pytest.mark.parametrize("case", ["fake", "too-many-bytes", "too-many-pixels"])
def test_invalid_upload_has_safe_422_and_preserves_old_image(avatar_root, settings, case):
    """图片资源超限或伪装在 HTTP 中统一映射 422，旧图仍可读取。"""
    user = get_user_model().objects.create_user(username="avatar-invalid-input")
    token = issue_token_pair(user, "android-cn").access_token

    async def exercise():
        """在同一账号先保存旧头像，再使用收紧的资源限制处理失败请求。"""
        client = AsyncClient()
        try:
            before = await _put(client, "android-cn", token)
            old = await client.get("/api/v1/android-cn/users/me/avatar", headers=_headers(token))
            old_bytes = await _body(old)
            upload = _image_upload(color="blue")
            if case == "fake":
                upload = SimpleUploadedFile("avatar.jpg", b"private-invalid-image", "image/jpeg")
            elif case == "too-many-bytes":
                settings.AVATAR_MAX_UPLOAD_BYTES = 1
            else:
                settings.AVATAR_MAX_PIXELS = 1
            rejected = await _put(client, "android-cn", token, fields={"file": upload})
            current = await client.get("/api/v1/android-cn/users/me/avatar", headers=_headers(token))
            return before, old_bytes, rejected, current, await _body(current)
        finally:
            await _close_connections()

    before, old_bytes, rejected, current, current_bytes = asyncio.run(exercise())
    assert before.status_code == current.status_code == 200
    assert rejected.status_code == 422
    assert rejected.json()["code"] == "INVALID_INPUT"
    assert rejected.json()["data"] is None
    assert b"private-invalid-image" not in rejected.content
    assert str(avatar_root).encode() not in rejected.content
    assert current_bytes == old_bytes
    assert len(list(avatar_root.rglob("*.jpg"))) == 1


def test_no_avatar_and_missing_registered_file_have_uniform_json_404(avatar_root):
    """从未设置和已登记文件丢失都返回统一 JSON 404，不暴露存储引用。"""
    user = get_user_model().objects.create_user(username="avatar-missing-file")
    token = issue_token_pair(user, "android-cn").access_token

    def remove_registered_file():
        """从真实数据库读取受控引用并模拟磁盘文件丢失。"""
        user.refresh_from_db()
        (avatar_root / user.avatar_storage_key).unlink()

    async def exercise():
        """对照有无登记引用的两种缺失场景。"""
        client = AsyncClient()
        try:
            empty = await client.get("/api/v1/android-cn/users/me/avatar", headers=_headers(token))
            uploaded = await _put(client, "android-cn", token)
            await sync_to_async(remove_registered_file, thread_sensitive=True)()
            missing = await client.get("/api/v1/android-cn/users/me/avatar", headers=_headers(token))
            return empty, uploaded, missing
        finally:
            await _close_connections()

    empty, uploaded, missing = asyncio.run(exercise())
    assert uploaded.status_code == 200
    for response in (empty, missing):
        assert response.status_code == 404
        assert response["Content-Type"].startswith("application/json")
        assert response.json()["code"] == "NOT_FOUND"
        assert response.json()["data"] is None
        assert str(avatar_root).encode() not in response.content
        assert user.avatar_storage_key.encode() not in response.content


def test_registration_response_does_not_gain_avatar_fields(avatar_root):
    """分离本人响应 schema 后注册仍只公开既有 ID 和用户名。"""
    async def exercise():
        """通过公开注册接口检查最终 JSON 字段集合。"""
        try:
            return await AsyncClient().post(
                "/api/v1/android-cn/auth/register",
                data=json.dumps({"username": "avatar-register-fields", "password": "Meadow-moon-542!strong"}),
                content_type="application/json",
            )
        finally:
            await _close_connections()

    response = asyncio.run(exercise())
    assert response.status_code == 201
    assert set(response.json()["data"]) == {"userId", "username"}
