"""通过隔离数据库上的真实 ASGI HTTP 验证账号维护及跨功能数据归属。"""

import http.client
import io
import json
import os
import shutil
import socket
import subprocess
import sys
import time
from contextlib import closing
from pathlib import Path
from uuid import uuid4

import pytest
from django.conf import settings
from django.contrib.auth import get_user_model
from django.db import connection
from PIL import Image
from redis import Redis

from tests.integration.account_settings_support import NEW_PASSWORD, PASSWORD, budget_key

pytestmark = pytest.mark.django_db(transaction=True)


@pytest.fixture
def live_account_api(tmp_path):
    """启动专用 ASGI 子进程，显式连接测试库并隔离全部磁盘目录。"""
    with closing(socket.socket()) as reservation:
        reservation.bind(("127.0.0.1", 0))
        port = reservation.getsockname()[1]
    database = connection.settings_dict
    environment = {
        **os.environ,
        "DJANGO_SETTINGS_MODULE": "config.settings",
        "DJANGO_SECRET_KEY": settings.SECRET_KEY,
        "JWT_SIGNING_KEY": settings.NINJA_JWT["SIGNING_KEY"],
        "DJANGO_ALLOWED_HOSTS": "127.0.0.1",
        "DJANGO_DEBUG": "false",
        "POSTGRES_DB": database["NAME"],
        "POSTGRES_USER": database["USER"],
        "POSTGRES_PASSWORD": database["PASSWORD"],
        "POSTGRES_HOST": database["HOST"],
        "POSTGRES_PORT": str(database["PORT"]),
        "LOG_DIR": str(tmp_path / "logs"),
        "TASK_DATA_ROOT": str(tmp_path / "tasks"),
        "MODEL_ARTIFACT_ROOT": str(tmp_path / "models"),
        "AVATAR_ROOT": str(tmp_path / "avatars"),
        "REDIS_URL": settings.REDIS_URL,
    }
    logs = (tmp_path / "asgi.log").open("w+")
    process = subprocess.Popen(
        [sys.executable, "-m", "uvicorn", "config.asgi:application", "--host", "127.0.0.1",
         "--port", str(port), "--no-access-log"],
        cwd=Path(__file__).resolve().parents[3], env=environment,
        stdout=logs, stderr=subprocess.STDOUT,
    )

    def request(method, path, *, body=None, token=None, raw=None, content_type=None):
        """向本次真实服务发送 HTTP，请求和响应字节不经过 Django 测试客户端。"""
        headers = {}
        if token is not None:
            headers["Authorization"] = f"Bearer {token}"
        if body is not None:
            raw = json.dumps(body).encode()
            headers["Content-Type"] = "application/json"
        if content_type is not None:
            headers["Content-Type"] = content_type
        with closing(http.client.HTTPConnection("127.0.0.1", port, timeout=5)) as client:
            client.request(method, f"/api/v1{path}", body=raw, headers=headers)
            response = client.getresponse()
            payload = response.read()
            response_headers = {key.lower(): value for key, value in response.getheaders()}
            data = json.loads(payload) if "application/json" in response_headers.get("content-type", "") else None
            return response.status, response_headers, payload, data

    try:
        deadline = time.monotonic() + 10
        while True:
            if process.poll() is not None:
                logs.seek(0)
                pytest.fail(f"隔离 ASGI 服务启动失败：{logs.read()}")
            try:
                ready = request("GET", "/android-cn/users/me")
                assert ready[0] == 401
                break
            except (ConnectionError, OSError):
                if time.monotonic() >= deadline:
                    pytest.fail("隔离 ASGI 服务未在时限内监听端口")
                time.sleep(0.05)
        yield request
    finally:
        process.terminate()
        try:
            process.wait(timeout=5)
        except subprocess.TimeoutExpired:
            process.kill()
            process.wait(timeout=5)
        logs.close()
        # 服务和文件均为本次测试专用，不保留头像、日志或其他临时目录。
        for directory in ("avatars", "logs", "tasks", "models"):
            shutil.rmtree(tmp_path / directory, ignore_errors=True)
        (tmp_path / "asgi.log").unlink(missing_ok=True)


def test_real_http_account_settings_preserve_identity_and_revoke_old_sessions(live_account_api, record_property):
    """完成反馈回复、头像生命周期及凭据撤销，旧名重注册不能取得原账号数据。"""
    request = live_account_api
    suffix = uuid4().hex
    original_name = f"http-original-{suffix}"
    renamed = f"http-renamed-{suffix}"
    created_ids = []
    observed = []

    def json_call(method, path, *, expected=200, body=None, token=None):
        """核对真实 HTTP 状态及统一 JSON 结构，并保留不含敏感正文的验收记录。"""
        status, headers, _, response = request(method, path, body=body, token=token)
        observed.append({"method": method, "path": path, "status": status})
        assert status == expected, response
        assert response["requestId"] == headers["x-request-id"]
        if expected >= 400:
            assert response["data"] is None
        return response["data"]

    def login(username, password, channel="android-cn", expected=200):
        """通过真实 HTTP 获取渠道令牌，失败结果不返回令牌。"""
        return json_call("POST", f"/{channel}/auth/login", expected=expected,
                         body={"username": username, "password": password})

    try:
        account = json_call("POST", "/android-cn/auth/register", expected=201,
                            body={"username": original_name, "password": PASSWORD})
        user_id = account["userId"]
        created_ids.append(user_id)
        user = get_user_model().objects.get(pk=user_id)
        user.is_staff = True
        user.save(update_fields={"is_staff"})
        manager = get_user_model().objects.create_user(
            username=f"http-manager-{suffix}", password=PASSWORD, is_staff=True,
        )
        created_ids.append(manager.pk)
        official = login(manager.username, PASSWORD, "manager")["accessToken"]
        pairs = {channel: login(original_name, PASSWORD, channel) for channel in ("android-cn", "wxapp", "manager")}
        token = pairs["android-cn"]["accessToken"]
        json_call("PATCH", "/android-cn/users/me/profile", token=token,
                  body={"name": "原账号资料", "heightCm": "172.50"})
        image = io.BytesIO()
        Image.new("RGBA", (24, 12), (100, 150, 200, 128)).save(image, "PNG")
        boundary = f"avatar-{suffix}"
        multipart = (
            f'--{boundary}\r\nContent-Disposition: form-data; name="file"; filename="../../avatar.png"\r\n'
            'Content-Type: image/png\r\n\r\n'
        ).encode() + image.getvalue() + f"\r\n--{boundary}--\r\n".encode()
        status, _, _, uploaded = request(
            "PUT", "/android-cn/users/me/avatar", token=token, raw=multipart,
            content_type=f"multipart/form-data; boundary={boundary}",
        )
        assert status == 200
        assert uploaded["data"]["avatarUrl"] == "/api/v1/android-cn/users/me/avatar"
        status, headers, picture, _ = request("GET", "/wxapp/users/me/avatar", token=pairs["wxapp"]["accessToken"])
        assert status == 200
        assert headers["content-type"] == "image/jpeg"
        assert headers["cache-control"] == "private, no-store"
        assert headers["x-content-type-options"] == "nosniff"
        with Image.open(io.BytesIO(picture)) as decoded:
            assert decoded.format == "JPEG"
            assert decoded.size == (24, 12)
        feedback = json_call("POST", "/android-cn/feedbacks", expected=201, token=token,
                             body={"category": "suggestion", "content": "保留原账号反馈", "appVersion": "1.0.0"})
        feedback_id = feedback["feedbackId"]
        assert feedback["reply"] is None
        reply = json_call("POST", f"/manager/feedbacks/{feedback_id}/reply", expected=201,
                          token=official, body={"content": "已收到官方回复"})
        read = json_call("GET", f"/android-cn/feedbacks/{feedback_id}", token=token)
        assert read["reply"] == reply
        assert set(reply) == {"content", "repliedAt"}
        assert "userId" not in read and "status" not in read
        changed = json_call("PATCH", "/android-cn/users/me/username", token=token,
                            body={"currentPassword": PASSWORD, "username": renamed})
        assert changed == {"userId": user_id, "username": renamed}
        for channel, pair in pairs.items():
            path = "/manager/feedbacks" if channel == "manager" else f"/{channel}/users/me"
            json_call("GET", path, expected=401, token=pair["accessToken"])
            for endpoint in ("refresh", "logout"):
                json_call("POST", f"/{channel}/auth/{endpoint}", expected=401,
                          body={"refreshToken": pair["refreshToken"]})
        replacement = json_call("POST", "/android-cn/auth/register", expected=201,
                                body={"username": original_name, "password": PASSWORD})
        created_ids.append(replacement["userId"])
        assert replacement["userId"] != user_id
        replacement_token = login(original_name, PASSWORD)["accessToken"]
        json_call("GET", f"/android-cn/feedbacks/{feedback_id}", expected=404, token=replacement_token)
        json_call("GET", "/android-cn/users/me/avatar", expected=404, token=replacement_token)
        assert json_call("GET", "/android-cn/users/me/profile", token=replacement_token)["name"] is None
        new_pair = login(renamed, PASSWORD)
        token = new_pair["accessToken"]
        me = json_call("GET", "/android-cn/users/me", token=token)
        assert me["userId"] == user_id
        assert me["avatarUrl"] == "/api/v1/android-cn/users/me/avatar"
        profile = json_call("GET", "/android-cn/users/me/profile", token=token)
        assert profile["name"] == "原账号资料"
        assert profile["heightCm"] == "172.50"
        assert json_call("GET", f"/android-cn/feedbacks/{feedback_id}", token=token)["reply"] == reply
        assert request("GET", "/android-cn/users/me/avatar", token=token)[2] == picture
        json_call("POST", "/android-cn/users/me/password", token=token,
                  body={"currentPassword": PASSWORD, "newPassword": NEW_PASSWORD})
        json_call("GET", "/android-cn/users/me", expected=401, token=token)
        json_call("POST", "/android-cn/auth/refresh", expected=401,
                  body={"refreshToken": new_pair["refreshToken"]})
        login(renamed, PASSWORD, expected=401)
        token = login(renamed, NEW_PASSWORD)["accessToken"]
        assert json_call("GET", "/android-cn/users/me", token=token)["userId"] == user_id
        assert json_call("GET", "/android-cn/users/me", token=replacement_token)["userId"] == replacement["userId"]
        json_call("GET", "/manager/feedbacks", token=official)
        json_call("DELETE", "/android-cn/users/me/avatar", token=token)
        json_call("GET", "/android-cn/users/me/avatar", expected=404, token=token)
        assert json_call("GET", "/android-cn/users/me", token=token)["avatarUrl"] is None
        record_property("http_checks", json.dumps(observed))
    finally:
        with Redis.from_url(settings.REDIS_URL) as client:
            if created_ids:
                client.delete(*(budget_key(user_id) for user_id in created_ids))
