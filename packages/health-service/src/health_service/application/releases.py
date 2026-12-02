"""编排官网静态站点部署、Android 原生归档发布与发布历史查询用例。"""

from __future__ import annotations

import logging
import re
from pathlib import Path
from typing import BinaryIO

from django.conf import settings
from django.db import IntegrityError, transaction
from django.utils import timezone

from health_service.application.release_exceptions import (
    ReleaseConflict,
    ReleaseInputInvalid,
    ReleaseStorageUnavailable,
)
from health_service.infrastructure.persistence import releases as release_persistence
from health_service.infrastructure.storage.releases import (
    AndroidReleaseStorage,
    ReleaseStorageConflictError,
    ReleaseStorageInputError,
    ReleaseStorageUnavailableError,
    StagedAndroidApk,
    WebsiteReleaseStorage,
)
from health_service.schemas.internal.releases import (
    AndroidReleaseData,
    AndroidReleasePageData,
    WebsiteDeploymentData,
)

logger = logging.getLogger(__name__)

_VERSION_PATTERN = re.compile(r"^[0-9A-Za-z._-]{1,32}$")
_POSITIVE_INT_PATTERN = re.compile(r"^[1-9][0-9]*$")
_SHA256_PATTERN = re.compile(r"^[0-9a-f]{64}$")
_MAX_VERSION_CODE = 2_147_483_647
_MAX_PACKAGE_ID = 9_223_372_036_854_775_807
_MAX_NOTES_LENGTH = 10_000


def _website_storage() -> WebsiteReleaseStorage:
    """按当前配置构建官网发布存储适配器。"""
    configured_root = settings.WEBSITE_DEPLOY_ROOT
    root = None if configured_root is None else Path(configured_root)
    return WebsiteReleaseStorage(root, max_zip_bytes=settings.WEBSITE_ZIP_MAX_BYTES)


def _android_storage() -> AndroidReleaseStorage:
    """按当前配置构建 Android 发布存储适配器。"""
    configured_root = settings.ANDROID_RELEASE_ROOT
    root = None if configured_root is None else Path(configured_root)
    return AndroidReleaseStorage(root, max_apk_bytes=settings.ANDROID_APK_MAX_BYTES)


def _parse_android_release_fields(
    *,
    version: str,
    version_code_raw: str,
    sha256: str,
    package_id_raw: str,
    notes_raw: str | None,
    filename: str,
) -> tuple[str, int, str, int, list[str]]:
    """严格校验 Android 发布元数据，拒绝前导零、空白、越界及非法后缀。"""
    if not filename or not filename.casefold().endswith(".apk"):
        raise ReleaseInputInvalid("上传文件必须为 .apk 格式")
    if not _VERSION_PATTERN.fullmatch(version):
        raise ReleaseInputInvalid("version 格式非法")
    if not _POSITIVE_INT_PATTERN.fullmatch(version_code_raw):
        raise ReleaseInputInvalid("versionCode 必须为无前导零的正整数")
    version_code = int(version_code_raw)
    if version_code > _MAX_VERSION_CODE:
        raise ReleaseInputInvalid("versionCode 超出 32 位正整数范围")
    if not _POSITIVE_INT_PATTERN.fullmatch(package_id_raw):
        raise ReleaseInputInvalid("packageId 必须为无前导零的正整数")
    package_id = int(package_id_raw)
    if package_id > _MAX_PACKAGE_ID:
        raise ReleaseInputInvalid("packageId 超出正整数范围")
    if not _SHA256_PATTERN.fullmatch(sha256):
        raise ReleaseInputInvalid("sha256 必须为 64 位小写十六进制")

    if notes_raw is None:
        notes: list[str] = []
    else:
        if len(notes_raw) > _MAX_NOTES_LENGTH:
            raise ReleaseInputInvalid("notes 原文超过长度上限")
        notes = [stripped for line in notes_raw.splitlines() if (stripped := line.strip())]
    return version, version_code, sha256, package_id, notes


def _check_android_version_order(*, version: str, version_code: int) -> None:
    """校验版本号唯一且版本码严格大于当前已发布最大值。"""
    if release_persistence.android_release_version_exists(version=version):
        raise ReleaseConflict("版本号已存在")
    current_max = release_persistence.read_max_android_version_code()
    if current_max is not None and version_code <= current_max:
        raise ReleaseConflict("versionCode 必须严格大于当前已发布版本")


def deploy_website(
    *,
    publisher_id: int,
    upload: BinaryIO,
    filename: str,
) -> WebsiteDeploymentData:
    """在锁外完成 zip 校验与解压，在咨询锁事务内原子切换软链并写入审计记录。"""
    if not filename or not filename.casefold().endswith(".zip"):
        raise ReleaseInputInvalid("上传文件必须为 .zip 格式")

    storage = _website_storage()
    try:
        prepared = storage.prepare_release(upload, filename=filename)
    except ReleaseStorageInputError as error:
        raise ReleaseInputInvalid(str(error)) from None
    except ReleaseStorageUnavailableError as error:
        logger.error("官网发布目录不可用", extra={"event": "release.website.storage_unavailable"})
        raise ReleaseStorageUnavailable(str(error)) from None

    try:
        # 禁止被外层事务包裹，避免外层回滚导致磁盘与数据库不一致
        with transaction.atomic(durable=True):
            release_persistence.acquire_release_advisory_lock(
                release_persistence.WEBSITE_DEPLOY_LOCK_KEY
            )
            deployed_at = timezone.now()
            deployment = release_persistence.create_website_deployment(
                release_dir=prepared.release_dir,
                file_count=prepared.file_count,
                deployed_at=deployed_at,
                publisher_id=publisher_id,
            )
            storage.activate_release(prepared.release_dir)
            return deployment
    except ReleaseStorageUnavailableError as error:
        storage.remove_release_dir(prepared.release_dir)
        logger.error(
            "官网版本软链原子切换失败，已回滚本次部署",
            extra={"event": "release.website.activate_failed", "releaseDir": prepared.release_dir},
        )
        raise ReleaseStorageUnavailable(str(error)) from None
    except BaseException:
        storage.remove_release_dir(prepared.release_dir)
        raise


def publish_android_release(
    *,
    publisher_id: int,
    upload: BinaryIO,
    filename: str,
    version: str,
    version_code_raw: str,
    sha256: str,
    package_id_raw: str,
    notes_raw: str | None = None,
) -> AndroidReleaseData:
    """流式校验 APK 后在咨询锁事务内串行落位不可变安装包、写库并原子更新 latest.json。"""
    parsed_version, version_code, expected_sha256, package_id, notes = (
        _parse_android_release_fields(
            version=version,
            version_code_raw=version_code_raw,
            sha256=sha256,
            package_id_raw=package_id_raw,
            notes_raw=notes_raw,
            filename=filename,
        )
    )

    storage = _android_storage()
    if storage.root is None:
        logger.error("Android 发布目录未配置", extra={"event": "release.android.storage_unavailable"})
        raise ReleaseStorageUnavailable("发布根目录未配置")

    # 锁外快速预检，避免明显冲突时先写入大体积临时 APK
    _check_android_version_order(version=parsed_version, version_code=version_code)

    staged: StagedAndroidApk | None = None
    try:
        staged = storage.stage_apk(
            upload,
            filename=filename,
            expected_sha256=expected_sha256,
        )
    except ReleaseStorageInputError as error:
        raise ReleaseInputInvalid(str(error)) from None
    except ReleaseStorageUnavailableError as error:
        logger.error("Android 发布目录不可用", extra={"event": "release.android.storage_unavailable"})
        raise ReleaseStorageUnavailable(str(error)) from None

    file_name = f"xinmu-{parsed_version}.apk"
    apk_url = f"/releases/android/{file_name}"
    committed_apk_path: Path | None = None

    try:
        with transaction.atomic(durable=True):
            release_persistence.acquire_release_advisory_lock(
                release_persistence.ANDROID_RELEASE_LOCK_KEY
            )
            _check_android_version_order(version=parsed_version, version_code=version_code)

            committed_apk_path = storage.commit_apk(staged, file_name=file_name)
            released_at = timezone.now()
            release = release_persistence.create_android_release(
                version=parsed_version,
                version_code=version_code,
                package_id=package_id,
                file_name=file_name,
                size_bytes=staged.size_bytes,
                sha256=staged.sha256,
                notes=notes,
                released_at=released_at,
                publisher_id=publisher_id,
            )
            storage.write_latest_manifest(
                version=release.version,
                version_code=release.version_code,
                size_bytes=release.size_bytes,
                sha256=release.sha256,
                package_id=release.package_id,
                apk_url=apk_url,
                released_at=release.released_at,
                notes=release.notes,
            )
            return release
    except ReleaseConflict:
        storage.cleanup_temp(staged.temp_path)
        raise
    except ReleaseStorageConflictError as error:
        storage.cleanup_temp(staged.temp_path)
        raise ReleaseConflict(str(error)) from None
    except IntegrityError as error:
        storage.remove_newly_committed_apk(committed_apk_path)
        storage.cleanup_temp(staged.temp_path)
        raise ReleaseConflict("发布记录唯一性冲突") from error
    except ReleaseStorageUnavailableError as error:
        storage.remove_newly_committed_apk(committed_apk_path)
        storage.cleanup_temp(staged.temp_path)
        logger.error(
            "Android 发布落盘或更新 latest.json 失败，已回滚本次发布",
            extra={"event": "release.android.commit_failed", "version": parsed_version},
        )
        raise ReleaseStorageUnavailable(str(error)) from None
    except BaseException:
        storage.remove_newly_committed_apk(committed_apk_path)
        storage.cleanup_temp(staged.temp_path)
        raise


def list_android_releases(*, offset: int = 0, limit: int = 20) -> AndroidReleasePageData:
    """按 id 倒序分页查询 Android 发布历史，不依赖发布磁盘目录配置。"""
    if offset < 0 or limit < 1 or limit > 100:
        raise ReleaseInputInvalid("分页参数越界")
    return release_persistence.list_android_releases(offset=offset, limit=limit)
