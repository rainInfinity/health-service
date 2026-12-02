"""验证发布持久化、咨询锁并发串行化、异常映射、版本冲突与失败回滚清理。"""

from __future__ import annotations

import hashlib
import io
import json
import os
import threading
import zipfile
from pathlib import Path

import pytest
from django.contrib.auth import get_user_model
from django.db import connections
from django.test import RequestFactory
from health_service.api.exceptions import (
    _handle_release_conflict,
    _handle_release_input_invalid,
    _handle_release_storage_unavailable,
)
from health_service.api.request_context import RequestContext
from health_service.application.release_exceptions import (
    ReleaseConflict,
    ReleaseInputInvalid,
    ReleaseStorageUnavailable,
)
from health_service.application.releases import (
    deploy_website,
    list_android_releases,
    publish_android_release,
)
from health_service.infrastructure.storage.releases import (
    AndroidReleaseStorage,
    ReleaseStorageUnavailableError,
    WebsiteReleaseStorage,
)
from health_service.models import AndroidRelease, WebsiteDeployment


def _zip_bytes(html: str) -> io.BytesIO:
    """构造含根 index.html 的合法官网 zip 字节流。"""
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", compression=zipfile.ZIP_DEFLATED) as archive:
        archive.writestr("index.html", html.encode("utf-8"))
        archive.writestr("assets/main.js", b"console.log('ok');")
    buf.seek(0)
    return buf


def _apk_payload(tag: str) -> tuple[bytes, str]:
    """生成模拟 APK 字节及其 64 位小写 SHA-256。"""
    content = f"PK\x03\x04apk-{tag}".encode()
    return content, hashlib.sha256(content).hexdigest()


def test_release_exception_handlers_map_to_stable_error_envelopes():
    """发布领域异常映射为统一的 422 / 409 / 500 JSON 封套且不泄露内部细节。"""
    request = RequestFactory().post("/api/v1/manager/releases/android")
    request._api_request_context = RequestContext(
        request_id="req-test-release-1",
        method="POST",
        started_at=0.0,
    )

    cases = [
        (_handle_release_input_invalid, ReleaseInputInvalid("bad"), 422, "INVALID_INPUT"),
        (_handle_release_conflict, ReleaseConflict("dup"), 409, "CONFLICT"),
        (
            _handle_release_storage_unavailable,
            ReleaseStorageUnavailable("/secret/disk/path"),
            500,
            "INTERNAL_ERROR",
        ),
    ]
    for handler, exc, expected_status, expected_code in cases:
        response = handler(request, exc)
        assert response.status_code == expected_status
        body = json.loads(response.content.decode("utf-8"))
        assert body["code"] == expected_code
        assert body["data"] is None
        assert body["requestId"]
        assert "/secret/disk/path" not in response.content.decode("utf-8")


@pytest.mark.django_db(transaction=True)
def test_android_release_strict_validation_and_notes_normalization(settings, tmp_path: Path):
    """验证字段严格校验、notes 规范化、版本冲突保护及分页倒序查询。"""
    settings.ANDROID_RELEASE_ROOT = tmp_path / "android"
    settings.ANDROID_APK_MAX_BYTES = 1024 * 1024
    manager = get_user_model().objects.create_user(username="rel-manager-1", is_staff=True)

    apk1, sha1 = _apk_payload("1.0.5")
    first = publish_android_release(
        publisher_id=manager.pk,
        upload=io.BytesIO(apk1),
        filename="app.apk",
        version="1.0.5",
        version_code_raw="6",
        sha256=sha1,
        package_id_raw="12345",
        notes_raw="  第一行更新 \r\n\n   \n  第二行更新\t\n",
    )
    assert first.version == "1.0.5"
    assert first.version_code == 6
    assert first.package_id == 12345
    assert first.apk_url == "/releases/android/xinmu-1.0.5.apk"
    assert first.notes == ["第一行更新", "第二行更新"]
    assert first.published_by.user_id == manager.pk
    assert first.published_by.username == "rel-manager-1"

    # 非法格式与 notes 超长均返回 ReleaseInputInvalid
    invalid_cases = [
        {"version": "1.0.6 bad"},
        {"version": ""},
        {"version_code_raw": "06"},
        {"version_code_raw": "0"},
        {"version_code_raw": "-1"},
        {"version_code_raw": str(2_147_483_648)},
        {"package_id_raw": "0123"},
        {"package_id_raw": "0"},
        {"sha256": sha1.upper()},
        {"filename": "wrong.zip"},
        {"notes_raw": "x" * 10_001},
    ]
    for overrides in invalid_cases:
        apk_bad, sha_bad = _apk_payload("bad")
        kwargs = {
            "publisher_id": manager.pk,
            "upload": io.BytesIO(apk_bad),
            "filename": "ok.apk",
            "version": "1.0.6",
            "version_code_raw": "7",
            "sha256": sha_bad,
            "package_id_raw": "12346",
            "notes_raw": None,
            **overrides,
        }
        with pytest.raises(ReleaseInputInvalid):
            publish_android_release(**kwargs)

    # 重复 version 或非严格递增 versionCode 均抛出 ReleaseConflict 且不覆盖旧包
    apk_dup, sha_dup = _apk_payload("dup")
    with pytest.raises(ReleaseConflict):
        publish_android_release(
            publisher_id=manager.pk,
            upload=io.BytesIO(apk_dup),
            filename="dup.apk",
            version="1.0.5",
            version_code_raw="7",
            sha256=sha_dup,
            package_id_raw="12346",
        )
    with pytest.raises(ReleaseConflict):
        publish_android_release(
            publisher_id=manager.pk,
            upload=io.BytesIO(apk_dup),
            filename="rollback.apk",
            version="1.0.6",
            version_code_raw="6",
            sha256=sha_dup,
            package_id_raw="12346",
        )
    assert (tmp_path / "android" / "xinmu-1.0.5.apk").read_bytes() == apk1

    # 发布第二版并校验倒序分页
    apk2, sha2 = _apk_payload("1.0.6")
    second = publish_android_release(
        publisher_id=manager.pk,
        upload=io.BytesIO(apk2),
        filename="app2.apk",
        version="1.0.6",
        version_code_raw="7",
        sha256=sha2,
        package_id_raw="12346",
    )
    assert second.notes == []

    # 未配置目录时历史查询依然可用
    settings.ANDROID_RELEASE_ROOT = None
    page = list_android_releases(offset=0, limit=20)
    assert page.total == 2
    assert [item.release_id for item in page.items] == [second.release_id, first.release_id]


@pytest.mark.django_db(transaction=True)
def test_android_release_rollback_cleans_new_apk_and_preserves_existing_latest(
    settings, tmp_path: Path, monkeypatch
):
    """写 latest.json 失败时回滚数据库并删除本次新建 APK，旧版 APK 与 latest.json 完好。"""
    android_root = tmp_path / "android"
    settings.ANDROID_RELEASE_ROOT = android_root
    settings.ANDROID_APK_MAX_BYTES = 1024 * 1024
    manager = get_user_model().objects.create_user(username="rel-manager-rb", is_staff=True)

    apk1, sha1 = _apk_payload("1.0.0")
    publish_android_release(
        publisher_id=manager.pk,
        upload=io.BytesIO(apk1),
        filename="v1.apk",
        version="1.0.0",
        version_code_raw="1",
        sha256=sha1,
        package_id_raw="100",
    )
    original_latest = (android_root / "latest.json").read_text(encoding="utf-8")

    def _boom(*args, **kwargs):
        raise ReleaseStorageUnavailableError("模拟写入 latest.json 失败")

    monkeypatch.setattr(AndroidReleaseStorage, "write_latest_manifest", _boom)

    apk2, sha2 = _apk_payload("1.0.1")
    with pytest.raises(ReleaseStorageUnavailable):
        publish_android_release(
            publisher_id=manager.pk,
            upload=io.BytesIO(apk2),
            filename="v2.apk",
            version="1.0.1",
            version_code_raw="2",
            sha256=sha2,
            package_id_raw="101",
        )

    assert AndroidRelease.objects.count() == 1
    assert not (android_root / "xinmu-1.0.1.apk").exists()
    assert (android_root / "xinmu-1.0.0.apk").read_bytes() == apk1
    assert (android_root / "latest.json").read_text(encoding="utf-8") == original_latest
    assert list((android_root / ".tmp").iterdir()) == []


@pytest.mark.django_db(transaction=True)
def test_website_deploy_rollback_cleans_new_dir_and_preserves_current(
    settings, tmp_path: Path, monkeypatch
):
    """软链原子切换失败时回滚数据库并清理本次解压目录，不影响已有线上版本。"""
    website_root = tmp_path / "website"
    settings.WEBSITE_DEPLOY_ROOT = website_root
    settings.WEBSITE_ZIP_MAX_BYTES = 1024 * 1024
    manager = get_user_model().objects.create_user(username="web-manager-rb", is_staff=True)

    first = deploy_website(publisher_id=manager.pk, upload=_zip_bytes("<h1>v1</h1>"), filename="v1.zip")
    current_target_before = os.readlink(website_root / "current")

    def _boom(*args, **kwargs):
        raise ReleaseStorageUnavailableError("模拟软链替换失败")

    monkeypatch.setattr(WebsiteReleaseStorage, "activate_release", _boom)
    with pytest.raises(ReleaseStorageUnavailable):
        deploy_website(publisher_id=manager.pk, upload=_zip_bytes("<h1>v2</h1>"), filename="v2.zip")

    assert WebsiteDeployment.objects.count() == 1
    assert os.readlink(website_root / "current") == current_target_before
    assert [p.name for p in (website_root / "releases").iterdir()] == [first.release_dir]


@pytest.mark.django_db(transaction=True)
def test_concurrent_android_publishing_preserves_monotonic_order_and_latest_consistency(
    settings, tmp_path: Path
):
    """并发提交 versionCode=6 与 7 时串行提交，数据库最大值与 latest.json 严格一致。"""
    android_root = tmp_path / "android"
    settings.ANDROID_RELEASE_ROOT = android_root
    settings.ANDROID_APK_MAX_BYTES = 1024 * 1024
    manager = get_user_model().objects.create_user(username="rel-manager-conc", is_staff=True)

    barrier = threading.Barrier(2)
    results: dict[int, object] = {}

    def _worker(version: str, code: int):
        apk_bytes, sha = _apk_payload(version)
        try:
            barrier.wait(timeout=5)
            results[code] = publish_android_release(
                publisher_id=manager.pk,
                upload=io.BytesIO(apk_bytes),
                filename=f"app-{version}.apk",
                version=version,
                version_code_raw=str(code),
                sha256=sha,
                package_id_raw=str(1000 + code),
            )
        except Exception as exc:  # noqa: BLE001
            results[code] = exc
        finally:
            connections.close_all()

    t1 = threading.Thread(target=_worker, args=("1.0.6", 6))
    t2 = threading.Thread(target=_worker, args=("1.0.7", 7))
    t1.start()
    t2.start()
    t1.join(timeout=15)
    t2.join(timeout=15)

    # 无论谁先拿到咨询锁：versionCode=7 必然成功；versionCode=6 要么先提交成功，要么后提交收到 ReleaseConflict
    assert not isinstance(results[7], Exception)
    assert (not isinstance(results[6], Exception)) or isinstance(results[6], ReleaseConflict)

    latest = json.loads((android_root / "latest.json").read_text(encoding="utf-8"))
    max_row = AndroidRelease.objects.order_by("-version_code").first()
    assert max_row is not None
    assert max_row.version_code == 7
    assert latest["versionCode"] == 7
    assert latest["version"] == "1.0.7"
    assert list((android_root / ".tmp").iterdir()) == []


@pytest.mark.django_db(transaction=True)
def test_concurrent_website_deployments_keep_current_matching_latest_audit_record(
    settings, tmp_path: Path
):
    """并发官网部署串行切换软链与审计落库，最终 current 指向最新一条审计记录。"""
    website_root = tmp_path / "website"
    settings.WEBSITE_DEPLOY_ROOT = website_root
    settings.WEBSITE_ZIP_MAX_BYTES = 1024 * 1024
    manager = get_user_model().objects.create_user(username="web-manager-conc", is_staff=True)

    barrier = threading.Barrier(2)
    errors: list[Exception] = []

    def _worker(tag: str):
        try:
            barrier.wait(timeout=5)
            deploy_website(
                publisher_id=manager.pk,
                upload=_zip_bytes(f"<h1>{tag}</h1>"),
                filename=f"{tag}.zip",
            )
        except Exception as exc:  # noqa: BLE001
            errors.append(exc)
        finally:
            connections.close_all()

    t1 = threading.Thread(target=_worker, args=("first",))
    t2 = threading.Thread(target=_worker, args=("second",))
    t1.start()
    t2.start()
    t1.join(timeout=15)
    t2.join(timeout=15)

    assert errors == []
    latest_record = WebsiteDeployment.objects.order_by("-id").first()
    assert latest_record is not None
    assert WebsiteDeployment.objects.count() == 2
    assert os.readlink(website_root / "current") == f"releases/{latest_record.release_dir}"
