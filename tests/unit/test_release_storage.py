"""验证官网静态包与 Android APK 存储适配器的安全校验、权限与原子落盘行为。"""

from __future__ import annotations

import hashlib
import io
import json
import os
import stat
import zipfile
from datetime import UTC, datetime
from pathlib import Path

import pytest
from health_service.infrastructure.storage.releases import (
    ALLOWED_WEBSITE_EXTENSIONS,
    AndroidReleaseStorage,
    ReleaseStorageConflictError,
    ReleaseStorageInputError,
    ReleaseStorageUnavailableError,
    WebsiteReleaseStorage,
)


def _build_zip(entries: list[tuple[str | zipfile.ZipInfo, bytes]]) -> io.BytesIO:
    """按给定条目列表构造内存 zip 字节流。"""
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", compression=zipfile.ZIP_DEFLATED) as archive:
        for item, data in entries:
            archive.writestr(item, data)
    buffer.seek(0)
    return buffer


def test_website_storage_extracts_sets_permissions_and_switches_atomically(tmp_path: Path):
    """官网构建包解压后显式设权 0755/0644、使用相对软链原子切换并保留历史版本。"""
    deploy_root = tmp_path / "website"
    storage = WebsiteReleaseStorage(deploy_root, max_zip_bytes=1024 * 1024)

    first_zip = _build_zip(
        [
            ("index.html", b"<h1>v1</h1>"),
            ("assets/app.JS", b"console.log(1);"),
            ("assets/logo.svg", b"<svg/>"),
        ]
    )
    old_umask = os.umask(0o077)
    try:
        first = storage.prepare_release(
            first_zip,
            filename="dist.ZIP",
            now=datetime(2026, 12, 1, 11, 0, 0, tzinfo=UTC),
        )
        storage.activate_release(first.release_dir)
    finally:
        os.umask(old_umask)

    assert first.file_count == 3
    assert first.release_dir.startswith("20261201-190000-")
    current_link = deploy_root / "current"
    assert current_link.is_symlink()
    assert os.readlink(current_link) == f"releases/{first.release_dir}"

    first_dir = deploy_root / "releases" / first.release_dir
    assert stat.S_IMODE(first_dir.stat().st_mode) == 0o755
    assert stat.S_IMODE((first_dir / "assets").stat().st_mode) == 0o755
    assert stat.S_IMODE((first_dir / "index.html").stat().st_mode) == 0o644
    assert stat.S_IMODE((first_dir / "assets" / "app.JS").stat().st_mode) == 0o644
    assert (current_link / "index.html").read_text(encoding="utf-8") == "<h1>v1</h1>"

    second_zip = _build_zip([("index.html", b"<h1>v2</h1>")])
    second = storage.prepare_release(
        second_zip,
        filename="site.zip",
        now=datetime(2026, 12, 1, 11, 5, 0, tzinfo=UTC),
    )
    storage.activate_release(second.release_dir)

    assert os.readlink(current_link) == f"releases/{second.release_dir}"
    assert (current_link / "index.html").read_text(encoding="utf-8") == "<h1>v2</h1>"
    assert (first_dir / "index.html").read_text(encoding="utf-8") == "<h1>v1</h1>"
    assert list((deploy_root / ".tmp").iterdir()) == []


def test_website_storage_allows_all_15_whitelisted_extensions(tmp_path: Path):
    """白名单内的全部 15 种静态扩展名均可正常通过校验并解压。"""
    assert len(ALLOWED_WEBSITE_EXTENSIONS) == 15
    entries: list[tuple[str | zipfile.ZipInfo, bytes]] = [("index.html", b"<html/>")]
    for idx, ext in enumerate(sorted(ALLOWED_WEBSITE_EXTENSIONS)):
        if ext == ".html":
            continue
        entries.append((f"assets/file_{idx}{ext}", b"data"))

    storage = WebsiteReleaseStorage(tmp_path / "website", max_zip_bytes=1024 * 1024)
    prepared = storage.prepare_release(_build_zip(entries), filename="all-exts.zip")
    assert prepared.file_count == 15


@pytest.mark.parametrize(
    ("filename", "payload"),
    [
        ("site.tar.gz", _build_zip([("index.html", b"ok")]).getvalue()),
        ("empty.zip", b""),
        ("broken.zip", b"not-a-zip-file"),
        ("too-big.zip", _build_zip([("index.html", b"x" * 2048)]).getvalue()),
    ],
)
def test_website_storage_rejects_invalid_archive_wrapper(
    tmp_path: Path, filename: str, payload: bytes
):
    """拒绝非 zip 后缀、空文件、损坏归档与超过上传上限的压缩包。"""
    deploy_root = tmp_path / "website"
    storage = WebsiteReleaseStorage(deploy_root, max_zip_bytes=100)
    with pytest.raises(ReleaseStorageInputError):
        storage.prepare_release(io.BytesIO(payload), filename=filename)
    releases_dir = deploy_root / "releases"
    assert not releases_dir.exists() or list(releases_dir.iterdir()) == []
    tmp_dir = deploy_root / ".tmp"
    assert not tmp_dir.exists() or list(tmp_dir.iterdir()) == []


@pytest.mark.parametrize(
    "entries",
    [
        [("sub/index.html", b"no root index")],
        [("index.html", b"ok"), ("../escape.html", b"bad")],
        [("index.html", b"ok"), ("a/../../escape.html", b"bad")],
        [("index.html", b"ok"), ("/etc/passwd.txt", b"bad")],
        [("index.html", b"ok"), ("C:/evil.html", b"bad")],
        [("index.html", b"ok"), ("C:evil.html", b"bad")],
        [("index.html", b"ok"), ("assets\\app.js", b"bad")],
        [("index.html", b"ok"), ("index.html", b"duplicate")],
        [("index.html", b"ok"), ("shell.php", b"<?php ?>")],
        [("index.html", b"ok"), ("run.sh", b"#!/bin/sh")],
        [("index.html", b"ok"), (".html", b"dotfile")],
    ],
)
def test_website_storage_rejects_unsafe_paths_and_extensions(
    tmp_path: Path, entries: list[tuple[str | zipfile.ZipInfo, bytes]]
):
    """拒绝缺根 index.html、路径穿越、绝对路径、驱动器前缀、反斜杠、重复路径与非白名单后缀。"""
    deploy_root = tmp_path / "website"
    storage = WebsiteReleaseStorage(deploy_root, max_zip_bytes=1024 * 1024)
    with pytest.raises(ReleaseStorageInputError):
        storage.prepare_release(_build_zip(entries), filename="unsafe.zip")
    assert list((deploy_root / "releases").iterdir()) == []


def test_website_storage_rejects_symlink_and_non_regular_zip_entries(tmp_path: Path):
    """拒绝归档中的符号链接与管道等非普通文件条目。"""
    deploy_root = tmp_path / "website"
    storage = WebsiteReleaseStorage(deploy_root, max_zip_bytes=1024 * 1024)

    symlink_info = zipfile.ZipInfo("link.html")
    symlink_info.external_attr = (stat.S_IFLNK | 0o777) << 16
    with pytest.raises(ReleaseStorageInputError):
        storage.prepare_release(
            _build_zip([("index.html", b"ok"), (symlink_info, b"/etc/passwd")]),
            filename="symlink.zip",
        )

    fifo_info = zipfile.ZipInfo("pipe.txt")
    fifo_info.external_attr = (stat.S_IFIFO | 0o644) << 16
    with pytest.raises(ReleaseStorageInputError):
        storage.prepare_release(
            _build_zip([("index.html", b"ok"), (fifo_info, b"")]),
            filename="fifo.zip",
        )
    assert list((deploy_root / "releases").iterdir()) == []


def test_website_storage_enforces_extracted_size_and_file_count_limits(tmp_path: Path):
    """拒绝解压总字节数或有效文件数超限的压缩包并清理残留。"""
    deploy_root = tmp_path / "website"
    storage = WebsiteReleaseStorage(
        deploy_root,
        max_zip_bytes=1024 * 1024,
        max_extracted_bytes=1024,
        max_file_count=3,
    )

    bomb_zip = _build_zip([("index.html", b"a" * 2048)])
    with pytest.raises(ReleaseStorageInputError):
        storage.prepare_release(bomb_zip, filename="bomb.zip")

    too_many_zip = _build_zip(
        [
            ("index.html", b"0"),
            ("a.txt", b"1"),
            ("b.txt", b"2"),
            ("c.txt", b"3"),
        ]
    )
    with pytest.raises(ReleaseStorageInputError):
        storage.prepare_release(too_many_zip, filename="many.zip")
    assert list((deploy_root / "releases").iterdir()) == []


def test_android_storage_stages_commits_and_writes_public_latest_json(tmp_path: Path):
    """Android 存储流式校验 SHA-256、不可覆盖落位 0644 并原子写入不含内部字段的 latest.json。"""
    release_root = tmp_path / "android"
    storage = AndroidReleaseStorage(release_root, max_apk_bytes=1024 * 1024)
    apk_bytes = b"PK\x03\x04fake-apk-binary-content"
    expected_sha256 = hashlib.sha256(apk_bytes).hexdigest()

    old_umask = os.umask(0o077)
    try:
        staged = storage.stage_apk(
            io.BytesIO(apk_bytes),
            filename="app-release.APK",
            expected_sha256=expected_sha256,
        )
        assert staged.size_bytes == len(apk_bytes)
        assert staged.sha256 == expected_sha256
        assert staged.temp_path.exists()

        final_path = storage.commit_apk(staged, file_name="xinmu-1.0.5.apk")
        latest_path = storage.write_latest_manifest(
            version="1.0.5",
            version_code=6,
            size_bytes=staged.size_bytes,
            sha256=staged.sha256,
            package_id=12345,
            apk_url="/releases/android/xinmu-1.0.5.apk",
            released_at=datetime(2026, 12, 1, 11, 30, 0, tzinfo=UTC),
            notes=["修复睡眠分析闪退", "优化蓝牙连接"],
        )
    finally:
        os.umask(old_umask)

    assert not staged.temp_path.exists()
    assert final_path == release_root / "xinmu-1.0.5.apk"
    assert final_path.read_bytes() == apk_bytes
    assert stat.S_IMODE(final_path.stat().st_mode) == 0o644
    assert stat.S_IMODE(latest_path.stat().st_mode) == 0o644

    manifest = json.loads(latest_path.read_text(encoding="utf-8"))
    assert manifest == {
        "version": "1.0.5",
        "versionCode": 6,
        "sizeBytes": len(apk_bytes),
        "sha256": expected_sha256,
        "packageId": 12345,
        "apkUrl": "/releases/android/xinmu-1.0.5.apk",
        "releasedAt": "2026-12-01 19:30:00",
        "notes": ["修复睡眠分析闪退", "优化蓝牙连接"],
    }
    assert "publishedBy" not in manifest
    assert "releaseId" not in manifest

    # 不可覆盖保护：同名落盘抛出冲突且旧文件完好
    duplicate_bytes = b"different-apk-bytes"
    duplicate_staged = storage.stage_apk(
        io.BytesIO(duplicate_bytes),
        filename="dup.apk",
        expected_sha256=hashlib.sha256(duplicate_bytes).hexdigest(),
    )
    with pytest.raises(ReleaseStorageConflictError):
        storage.commit_apk(duplicate_staged, file_name="xinmu-1.0.5.apk")
    storage.cleanup_temp(duplicate_staged.temp_path)
    assert final_path.read_bytes() == apk_bytes
    assert list((release_root / ".tmp").iterdir()) == []


def test_android_storage_rejects_bad_suffix_empty_oversize_and_sha256_mismatch(tmp_path: Path):
    """Android 暂存拒绝非法后缀、空文件、超限文件与摘要不匹配，并立即清理临时文件。"""
    release_root = tmp_path / "android"
    storage = AndroidReleaseStorage(release_root, max_apk_bytes=16)

    with pytest.raises(ReleaseStorageInputError):
        storage.stage_apk(io.BytesIO(b"123"), filename="app.zip", expected_sha256="a" * 64)

    with pytest.raises(ReleaseStorageInputError):
        storage.stage_apk(
            io.BytesIO(b""),
            filename="empty.apk",
            expected_sha256=hashlib.sha256(b"").hexdigest(),
        )

    oversize = b"x" * 17
    with pytest.raises(ReleaseStorageInputError):
        storage.stage_apk(
            io.BytesIO(oversize),
            filename="big.apk",
            expected_sha256=hashlib.sha256(oversize).hexdigest(),
        )

    with pytest.raises(ReleaseStorageInputError):
        storage.stage_apk(io.BytesIO(b"hello"), filename="bad-hash.apk", expected_sha256="0" * 64)

    tmp_dir = release_root / ".tmp"
    assert not tmp_dir.exists() or list(tmp_dir.iterdir()) == []


def test_release_storages_fail_closed_when_root_missing_or_not_writable(tmp_path: Path):
    """未配置根目录、路径被文件占用或目录只读时均拒绝写入且不留半成品。"""
    valid_zip = _build_zip([("index.html", b"ok")]).getvalue()
    apk_bytes = b"apk-content"
    apk_hash = hashlib.sha256(apk_bytes).hexdigest()

    # 未配置根目录
    with pytest.raises(ReleaseStorageUnavailableError):
        WebsiteReleaseStorage(None, max_zip_bytes=1024).prepare_release(
            io.BytesIO(valid_zip), filename="site.zip"
        )
    with pytest.raises(ReleaseStorageUnavailableError):
        AndroidReleaseStorage(None, max_apk_bytes=1024).stage_apk(
            io.BytesIO(apk_bytes), filename="a.apk", expected_sha256=apk_hash
        )

    # 根目录被普通文件占用
    occupied = tmp_path / "occupied"
    occupied.write_text("file", encoding="utf-8")
    with pytest.raises(ReleaseStorageUnavailableError):
        WebsiteReleaseStorage(occupied, max_zip_bytes=1024).prepare_release(
            io.BytesIO(valid_zip), filename="site.zip"
        )
    with pytest.raises(ReleaseStorageUnavailableError):
        AndroidReleaseStorage(occupied, max_apk_bytes=1024).stage_apk(
            io.BytesIO(apk_bytes), filename="a.apk", expected_sha256=apk_hash
        )

    # 只读目录（在非 root 用户下生效）
    if os.geteuid() != 0:
        readonly_dir = tmp_path / "readonly"
        readonly_dir.mkdir(mode=0o555)
        try:
            with pytest.raises(ReleaseStorageUnavailableError):
                WebsiteReleaseStorage(readonly_dir, max_zip_bytes=1024).prepare_release(
                    io.BytesIO(valid_zip), filename="site.zip"
                )
            with pytest.raises(ReleaseStorageUnavailableError):
                AndroidReleaseStorage(readonly_dir, max_apk_bytes=1024).stage_apk(
                    io.BytesIO(apk_bytes), filename="a.apk", expected_sha256=apk_hash
                )
        finally:
            os.chmod(readonly_dir, 0o755)
