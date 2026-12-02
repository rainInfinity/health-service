"""验证管理端官网部署、Android 发布与历史查询的 HTTP 行为、鉴权、严格校验与 OpenAPI 契约。"""

from __future__ import annotations

import asyncio
import hashlib
import io
import json
import os
import re
import zipfile
from pathlib import Path

import pytest
from asgiref.sync import sync_to_async
from django.contrib.auth import get_user_model
from django.core.files.uploadedfile import SimpleUploadedFile
from django.db import connections
from django.test import AsyncClient, Client
from health_service.infrastructure.auth.tokens import issue_token_pair
from health_service.models import AndroidRelease, WebsiteDeployment

pytestmark = pytest.mark.django_db(transaction=True)
_BEIJING_DT_RE = re.compile(r"^[0-9]{4}-[0-9]{2}-[0-9]{2} [0-9]{2}:[0-9]{2}:[0-9]{2}$")


def _headers(token: str | None) -> dict[str, str]:
    """仅通过 Authorization Bearer 头传递令牌。"""
    return {} if token is None else {"Authorization": f"Bearer {token}"}


def _build_zip_upload(entries: list[tuple[str, bytes]], name: str = "site.zip") -> SimpleUploadedFile:
    """构造内存 zip 上传文件对象。"""
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", compression=zipfile.ZIP_DEFLATED) as archive:
        for path, content in entries:
            archive.writestr(path, content)
    return SimpleUploadedFile(name, buffer.getvalue(), content_type="application/zip")


def _build_apk_upload(
    payload: bytes, name: str = "xinmu-release.apk"
) -> tuple[SimpleUploadedFile, str]:
    """构造内存 apk 上传文件对象及其 64 位小写 SHA-256。"""
    sha = hashlib.sha256(payload).hexdigest()
    return (
        SimpleUploadedFile(name, payload, content_type="application/vnd.android.package-archive"),
        sha,
    )


async def _close_connections() -> None:
    """释放异步接口同步线程创建的数据库连接。"""
    await sync_to_async(connections.close_all, thread_sensitive=True)()


@pytest.fixture
def release_env(settings, tmp_path: Path):
    """准备隔离发布目录、管理账号、普通账号及多渠道令牌。"""
    settings.WEBSITE_DEPLOY_ROOT = tmp_path / "website"
    settings.ANDROID_RELEASE_ROOT = tmp_path / "android"
    settings.WEBSITE_ZIP_MAX_BYTES = 1024 * 1024
    settings.ANDROID_APK_MAX_BYTES = 1024 * 1024

    users = get_user_model()
    manager = users.objects.create_user(username="release-api-manager", is_staff=True)
    ordinary = users.objects.create_user(username="release-api-user", is_staff=False)
    tokens = {
        "manager": issue_token_pair(manager, "manager").access_token,
        "staff_ordinary": issue_token_pair(manager, "android-cn").access_token,
        "ordinary": issue_token_pair(ordinary, "android-cn").access_token,
        "forged_manager": issue_token_pair(ordinary, "manager").access_token,
    }
    return tmp_path, manager, ordinary, tokens


def test_release_endpoints_enforce_manager_channel_and_live_staff_status(release_env):
    """未认证返回 401；普通令牌、伪造管理令牌及撤权管理账号返回 403 且不写入文件。"""
    tmp_path, manager, _, tokens = release_env

    async def exercise():
        client = AsyncClient()
        try:
            # 未携带令牌 -> 401
            r1 = await client.post(
                "/api/v1/manager/website/deploy",
                data={"file": _build_zip_upload([("index.html", b"hi")])},
            )
            apk_upload, sha = _build_apk_upload(b"apk-auth-test")
            r2 = await client.post(
                "/api/v1/manager/releases/android",
                data={
                    "file": apk_upload,
                    "version": "1.0.0",
                    "versionCode": "1",
                    "sha256": sha,
                    "packageId": "10",
                },
            )
            r3 = await client.get("/api/v1/manager/releases/android")
            for resp in (r1, r2, r3):
                assert resp.status_code == 401
                assert resp.json()["code"] == "INVALID_TOKEN"
                assert resp.json()["data"] is None

            # 非管理渠道或无管理权限 -> 403
            for bad_token in (
                tokens["ordinary"],
                tokens["staff_ordinary"],
                tokens["forged_manager"],
            ):
                hdrs = _headers(bad_token)
                w = await client.post(
                    "/api/v1/manager/website/deploy",
                    data={"file": _build_zip_upload([("index.html", b"hi")])},
                    headers=hdrs,
                )
                apk_u, apk_sha = _build_apk_upload(b"apk-auth-403")
                a = await client.post(
                    "/api/v1/manager/releases/android",
                    data={
                        "file": apk_u,
                        "version": "1.0.0",
                        "versionCode": "1",
                        "sha256": apk_sha,
                        "packageId": "10",
                    },
                    headers=hdrs,
                )
                g = await client.get("/api/v1/manager/releases/android", headers=hdrs)
                for resp in (w, a, g):
                    assert resp.status_code == 403
                    assert resp.json()["code"] == "CHANNEL_FORBIDDEN"
                    assert resp.json()["data"] is None

            # 撤销管理权限后同一令牌逐请求被拒
            manager.is_staff = False
            await sync_to_async(manager.save, thread_sensitive=True)(update_fields={"is_staff"})
            revoked_get = await client.get(
                "/api/v1/manager/releases/android", headers=_headers(tokens["manager"])
            )
            assert revoked_get.status_code == 403
            assert revoked_get.json()["code"] == "CHANNEL_FORBIDDEN"

            # 停用账号后返回 401 INVALID_TOKEN
            manager.is_staff = True
            manager.is_active = False
            await sync_to_async(manager.save, thread_sensitive=True)(
                update_fields={"is_staff", "is_active"}
            )
            inactive_get = await client.get(
                "/api/v1/manager/releases/android", headers=_headers(tokens["manager"])
            )
            assert inactive_get.status_code == 401
            assert inactive_get.json()["code"] == "INVALID_TOKEN"
        finally:
            await _close_connections()

    asyncio.run(exercise())
    assert not (tmp_path / "website").exists()
    assert not (tmp_path / "android").exists()
    assert WebsiteDeployment.objects.count() == 0
    assert AndroidRelease.objects.count() == 0


def test_website_deploy_happy_path_and_strict_validation(release_env):
    """官网部署成功返回 201 与北京时间，两次部署原子切换并保留旧版本；非法请求返回 422。"""
    tmp_path, manager, _, tokens = release_env
    website_root = tmp_path / "website"

    async def exercise():
        client = AsyncClient()
        hdrs = _headers(tokens["manager"])
        try:
            # 1. 正常连续部署两次
            first = await client.post(
                "/api/v1/manager/website/deploy",
                data={"file": _build_zip_upload([("index.html", b"<h1>v1</h1>"), ("app.js", b"1")])},
                headers=hdrs,
            )
            assert first.status_code == 201
            first_body = first.json()
            assert first_body["code"] == "OK"
            assert first_body["requestId"]
            d1 = first_body["data"]
            assert set(d1) == {"deploymentId", "fileCount", "deployedAt", "publishedBy"}
            assert d1["fileCount"] == 2
            assert _BEIJING_DT_RE.fullmatch(d1["deployedAt"])
            assert d1["publishedBy"] == {"userId": manager.pk, "username": manager.username}
            first_target = os.readlink(website_root / "current")
            assert first_target.startswith("releases/")

            second = await client.post(
                "/api/v1/manager/website/deploy",
                data={"file": _build_zip_upload([("index.html", b"<h1>v2</h1>")])},
                headers=hdrs,
            )
            assert second.status_code == 201
            second_target = os.readlink(website_root / "current")
            assert second_target != first_target
            assert (website_root / "current" / "index.html").read_text(encoding="utf-8") == "<h1>v2</h1>"
            assert (website_root / first_target / "index.html").read_text(encoding="utf-8") == "<h1>v1</h1>"

            # 2. 非 multipart、未知字段、重复 file、危险压缩包均返回 422 且不改变线上版本
            non_mp = await client.post(
                "/api/v1/manager/website/deploy",
                data=json.dumps({"file": "nope"}),
                content_type="application/json",
                headers=hdrs,
            )
            extra_field = await client.post(
                "/api/v1/manager/website/deploy",
                data={"file": _build_zip_upload([("index.html", b"v3")]), "extra": "bad"},
                headers=hdrs,
            )
            dup_file = await client.post(
                "/api/v1/manager/website/deploy",
                data={
                    "file": [
                        _build_zip_upload([("index.html", b"v3")], "a.zip"),
                        _build_zip_upload([("index.html", b"v3")], "b.zip"),
                    ]
                },
                headers=hdrs,
            )
            unsafe_zip = await client.post(
                "/api/v1/manager/website/deploy",
                data={"file": _build_zip_upload([("index.html", b"ok"), ("../evil.txt", b"x")])},
                headers=hdrs,
            )
            for bad in (non_mp, extra_field, dup_file, unsafe_zip):
                assert bad.status_code == 422
                assert bad.json()["code"] == "INVALID_INPUT"
                assert bad.json()["data"] is None

            assert os.readlink(website_root / "current") == second_target
        finally:
            await _close_connections()

    asyncio.run(exercise())


def test_android_release_publish_conflict_validation_and_pagination(release_env):
    """Android 发布成功返回 201 与公开 latest.json；非法表单/查询 422；冲突 409；分页倒序 200。"""
    tmp_path, manager, _, tokens = release_env
    android_root = tmp_path / "android"

    async def exercise():
        client = AsyncClient()
        hdrs = _headers(tokens["manager"])
        try:
            # 1. 首次发布成功（含多行 notes 规范化）
            apk1_bytes = b"PK\x03\x04android-1.0.5"
            apk1, sha1 = _build_apk_upload(apk1_bytes, "app-1.0.5.apk")
            created1 = await client.post(
                "/api/v1/manager/releases/android",
                data={
                    "file": apk1,
                    "version": "1.0.5",
                    "versionCode": "6",
                    "sha256": sha1,
                    "packageId": "12345",
                    "notes": " 修复登录 \n\n  新增心率趋势  \n",
                },
                headers=hdrs,
            )
            assert created1.status_code == 201
            d1 = created1.json()["data"]
            assert set(d1) == {
                "releaseId",
                "version",
                "versionCode",
                "sizeBytes",
                "sha256",
                "packageId",
                "apkUrl",
                "releasedAt",
                "notes",
                "publishedBy",
            }
            assert d1["version"] == "1.0.5"
            assert d1["versionCode"] == 6
            assert d1["sizeBytes"] == len(apk1_bytes)
            assert d1["sha256"] == sha1
            assert d1["packageId"] == 12345
            assert d1["apkUrl"] == "/releases/android/xinmu-1.0.5.apk"
            assert _BEIJING_DT_RE.fullmatch(d1["releasedAt"])
            assert d1["notes"] == ["修复登录", "新增心率趋势"]
            assert d1["publishedBy"] == {"userId": manager.pk, "username": manager.username}

            latest_json = json.loads((android_root / "latest.json").read_text(encoding="utf-8"))
            assert latest_json["apkUrl"] == "/releases/android/xinmu-1.0.5.apk"
            assert latest_json["releasedAt"] == d1["releasedAt"]
            assert "publishedBy" not in latest_json
            assert "releaseId" not in latest_json

            # 2. 严格表单校验：未知字段、重复字段、缺失字段、摘要不匹配 -> 422
            apk_bad, sha_bad = _build_apk_upload(b"apk-bad", "bad.apk")
            unknown_field = await client.post(
                "/api/v1/manager/releases/android",
                data={
                    "file": apk_bad,
                    "version": "1.0.6",
                    "versionCode": "7",
                    "sha256": sha_bad,
                    "packageId": "12346",
                    "unknown": "x",
                },
                headers=hdrs,
            )
            apk_dup_f, sha_dup_f = _build_apk_upload(b"apk-dup-field", "dup.apk")
            dup_field = await client.post(
                "/api/v1/manager/releases/android",
                data={
                    "file": apk_dup_f,
                    "version": ["1.0.6", "1.0.7"],
                    "versionCode": "7",
                    "sha256": sha_dup_f,
                    "packageId": "12346",
                },
                headers=hdrs,
            )
            missing_field = await client.post(
                "/api/v1/manager/releases/android",
                data={
                    "file": _build_apk_upload(b"apk-miss")[0],
                    "version": "1.0.6",
                    "versionCode": "7",
                    "sha256": sha_bad,
                },
                headers=hdrs,
            )
            wrong_sha = await client.post(
                "/api/v1/manager/releases/android",
                data={
                    "file": _build_apk_upload(b"apk-wrong-sha")[0],
                    "version": "1.0.6",
                    "versionCode": "7",
                    "sha256": "0" * 64,
                    "packageId": "12346",
                },
                headers=hdrs,
            )
            for resp in (unknown_field, dup_field, missing_field, wrong_sha):
                assert resp.status_code == 422
                assert resp.json()["code"] == "INVALID_INPUT"
                assert resp.json()["data"] is None

            # 3. 冲突校验：同 version 或非严格递增 versionCode -> 409
            apk_conf, sha_conf = _build_apk_upload(b"apk-conflict", "conf.apk")
            dup_version = await client.post(
                "/api/v1/manager/releases/android",
                data={
                    "file": apk_conf,
                    "version": "1.0.5",
                    "versionCode": "7",
                    "sha256": sha_conf,
                    "packageId": "12346",
                },
                headers=hdrs,
            )
            apk_low, sha_low = _build_apk_upload(b"apk-low", "low.apk")
            low_code = await client.post(
                "/api/v1/manager/releases/android",
                data={
                    "file": apk_low,
                    "version": "1.0.6",
                    "versionCode": "6",
                    "sha256": sha_low,
                    "packageId": "12346",
                },
                headers=hdrs,
            )
            for resp in (dup_version, low_code):
                assert resp.status_code == 409
                assert resp.json()["code"] == "CONFLICT"
                assert resp.json()["data"] is None
            assert (android_root / "xinmu-1.0.5.apk").read_bytes() == apk1_bytes

            # 4. 第二次发布并检验倒序分页与非法查询参数
            apk2, sha2 = _build_apk_upload(b"PK\x03\x04android-1.0.6", "app-1.0.6.apk")
            created2 = await client.post(
                "/api/v1/manager/releases/android",
                data={
                    "file": apk2,
                    "version": "1.0.6",
                    "versionCode": "7",
                    "sha256": sha2,
                    "packageId": "12346",
                },
                headers=hdrs,
            )
            assert created2.status_code == 201
            d2 = created2.json()["data"]
            assert d2["notes"] == []

            page = await client.get("/api/v1/manager/releases/android?offset=0&limit=1", headers=hdrs)
            assert page.status_code == 200
            page_data = page.json()["data"]
            assert page_data["total"] == 2
            assert page_data["offset"] == 0
            assert page_data["limit"] == 1
            assert len(page_data["items"]) == 1
            assert page_data["items"][0]["releaseId"] == d2["releaseId"]

            page2 = await client.get(
                "/api/v1/manager/releases/android?offset=1&limit=20", headers=hdrs
            )
            assert page2.status_code == 200
            assert [i["releaseId"] for i in page2.json()["data"]["items"]] == [d1["releaseId"]]

            for bad_query in (
                "offset=-1",
                "limit=0",
                "limit=101",
                "unknown=1",
                "offset=abc",
                "offset=0&offset=1",
            ):
                bad_resp = await client.get(
                    f"/api/v1/manager/releases/android?{bad_query}", headers=hdrs
                )
                assert bad_resp.status_code == 422, f"Expected 422 for query: {bad_query}"
                assert bad_resp.json()["code"] == "INVALID_INPUT"
        finally:
            await _close_connections()

    asyncio.run(exercise())


def test_unconfigured_release_roots_return_500_for_uploads_while_list_remains_200(settings):
    """未配置发布根目录时上传接口返回 500 INTERNAL_ERROR，历史查询接口仍返回 200。"""
    settings.WEBSITE_DEPLOY_ROOT = None
    settings.ANDROID_RELEASE_ROOT = None
    manager = get_user_model().objects.create_user(username="release-unconfigured", is_staff=True)
    token = issue_token_pair(manager, "manager").access_token

    async def exercise():
        client = AsyncClient()
        hdrs = _headers(token)
        try:
            web_resp = await client.post(
                "/api/v1/manager/website/deploy",
                data={"file": _build_zip_upload([("index.html", b"ok")])},
                headers=hdrs,
            )
            apk_u, sha = _build_apk_upload(b"apk-unconfigured")
            and_resp = await client.post(
                "/api/v1/manager/releases/android",
                data={
                    "file": apk_u,
                    "version": "1.0.0",
                    "versionCode": "1",
                    "sha256": sha,
                    "packageId": "10",
                },
                headers=hdrs,
            )
            for resp in (web_resp, and_resp):
                assert resp.status_code == 500
                assert resp.json()["code"] == "INTERNAL_ERROR"
                assert resp.json()["data"] is None

            list_resp = await client.get("/api/v1/manager/releases/android", headers=hdrs)
            assert list_resp.status_code == 200
            assert list_resp.json()["data"] == {"items": [], "total": 0, "offset": 0, "limit": 20}
        finally:
            await _close_connections()

    asyncio.run(exercise())


def test_release_routes_are_documented_accurately_in_openapi():
    """OpenAPI 文档准确声明三个管理端发布路径、multipart 契约与 201/200 响应。"""
    response = Client().get("/api/v1/openapi.json")
    assert response.status_code == 200
    schema = response.json()
    paths = schema["paths"]

    website_op = paths["/api/v1/manager/website/deploy"]["post"]
    website_mp = website_op["requestBody"]["content"]["multipart/form-data"]["schema"]
    assert website_mp["required"] == ["file"]
    assert website_mp["additionalProperties"] is False
    assert "201" in website_op["responses"]

    android_post = paths["/api/v1/manager/releases/android"]["post"]
    android_mp = android_post["requestBody"]["content"]["multipart/form-data"]["schema"]
    assert android_mp["required"] == ["file", "version", "versionCode", "sha256", "packageId"]
    assert android_mp["additionalProperties"] is False
    assert set(android_mp["properties"]) == {
        "file",
        "version",
        "versionCode",
        "sha256",
        "packageId",
        "notes",
    }
    assert "201" in android_post["responses"]

    android_get = paths["/api/v1/manager/releases/android"]["get"]
    param_names = {param["name"] for param in android_get["parameters"]}
    assert param_names == {"offset", "limit"}
    assert "200" in android_get["responses"]
