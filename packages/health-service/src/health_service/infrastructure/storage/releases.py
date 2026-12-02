"""提供官网静态构建包与 Android 归档 APK 的安全校验、原子落盘与权限保障。"""

from __future__ import annotations

import hashlib
import json
import os
import secrets
import shutil
import stat
import zipfile
import zlib
from collections.abc import Iterator
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path, PurePosixPath, PureWindowsPath
from typing import BinaryIO
from uuid import uuid4
from zoneinfo import ZoneInfo

from health_service.time_formats import format_beijing_datetime

_BEIJING = ZoneInfo("Asia/Shanghai")
_STREAM_CHUNK_SIZE = 1024 * 1024

# 官网静态构建包允许的扩展名白名单（大小写不敏感）
ALLOWED_WEBSITE_EXTENSIONS = frozenset(
    {
        ".html",
        ".css",
        ".js",
        ".svg",
        ".png",
        ".jpg",
        ".jpeg",
        ".webp",
        ".ico",
        ".json",
        ".txt",
        ".woff",
        ".woff2",
        ".webmanifest",
        ".xml",
    }
)
MAX_WEBSITE_EXTRACTED_BYTES = 100 * 1024 * 1024
MAX_WEBSITE_FILE_COUNT = 2000


class ReleaseStorageInputError(Exception):
    """表示上传文件内容、大小、结构或摘要不满足发布约束。"""


class ReleaseStorageConflictError(Exception):
    """表示目标不可变发布文件已存在，禁止覆盖。"""


class ReleaseStorageUnavailableError(Exception):
    """表示发布根目录未配置、不可读写或发生底层磁盘异常。"""


@dataclass(frozen=True, slots=True)
class PreparedWebsiteRelease:
    """保存已校验并解压到独立版本目录、等待原子切换的官网构建结果。"""

    release_dir: str  # 相对 releases/ 下的版本目录名，格式 <YYYYMMDD-HHMMSS>-<6位hex>
    file_count: int  # 解压后的有效普通静态文件总数


@dataclass(frozen=True, slots=True)
class StagedAndroidApk:
    """保存已流式写入 .tmp 并完成完整性核对的暂存 APK 信息。"""

    temp_path: Path  # .tmp 目录内的临时文件绝对路径
    size_bytes: int  # 实算字节数，严格大于零
    sha256: str  # 实算 64 位小写十六进制 SHA-256


def _iter_upload_chunks(upload: BinaryIO) -> Iterator[bytes]:
    """兼容 Django UploadedFile 与标准文件流的分块读取。"""
    chunks = getattr(upload, "chunks", None)
    if callable(chunks):
        for chunk in chunks(chunk_size=_STREAM_CHUNK_SIZE):
            if chunk:
                yield chunk
        return
    if hasattr(upload, "seek"):
        try:
            upload.seek(0)
        except (OSError, ValueError):
            pass
    while True:
        chunk = upload.read(_STREAM_CHUNK_SIZE)
        if not chunk:
            break
        yield chunk


def _fsync_directory(directory: Path) -> None:
    """尽量将目录项变更落盘，避免忽略文件系统对目录 fsync 的限制。"""
    try:
        descriptor = os.open(directory, os.O_RDONLY)
    except OSError:
        return
    try:
        os.fsync(descriptor)
    except OSError:
        pass
    finally:
        os.close(descriptor)


def _ensure_writable_root(root: Path | None) -> Path:
    """验证发布根目录已配置、存在且当前进程具备读写遍历权限。"""
    if root is None:
        raise ReleaseStorageUnavailableError("发布根目录未配置")
    resolved = Path(os.path.abspath(root))
    try:
        existed = resolved.exists()
        resolved.mkdir(parents=True, exist_ok=True)
        if not existed:
            os.chmod(resolved, 0o755)
    except OSError:
        raise ReleaseStorageUnavailableError("发布根目录不可创建") from None
    if not resolved.is_dir() or not os.access(resolved, os.R_OK | os.W_OK | os.X_OK):
        raise ReleaseStorageUnavailableError("发布根目录不可读写")
    return resolved


def _ensure_public_subdir(parent: Path, name: str) -> Path:
    """确保发布根下的工作子目录存在并具备 0755 权限。"""
    subdir = parent / name
    try:
        subdir.mkdir(parents=True, exist_ok=True)
        os.chmod(subdir, 0o755)
    except OSError:
        raise ReleaseStorageUnavailableError("发布子目录不可用") from None
    if not subdir.is_dir() or not os.access(subdir, os.R_OK | os.W_OK | os.X_OK):
        raise ReleaseStorageUnavailableError("发布子目录不可读写")
    return subdir


def _validate_zip_entry_mode(info: zipfile.ZipInfo) -> None:
    """拒绝符号链接、设备节点、管道等非普通文件条目。"""
    unix_mode = info.external_attr >> 16
    file_type = stat.S_IFMT(unix_mode)
    if file_type != 0:
        if info.is_dir():
            if not stat.S_ISDIR(unix_mode):
                raise ReleaseStorageInputError("压缩包包含非目录特殊条目")
            return
        if not stat.S_ISREG(unix_mode):
            raise ReleaseStorageInputError("压缩包包含符号链接或非普通文件")
        return
    # 未携带 Unix 模式位时，仍拒绝以 DOS 目录属性伪装的文件条目
    if not info.is_dir() and (info.external_attr & 0x10):
        raise ReleaseStorageInputError("压缩包包含非法目录条目")


def _normalize_zip_entry_path(raw_name: str, *, is_dir: bool) -> str:
    """校验归档条目路径安全并返回规范化后的相对路径。"""
    if not raw_name or "\x00" in raw_name or "\\" in raw_name:
        raise ReleaseStorageInputError("压缩包条目路径非法")
    if raw_name.startswith("/"):
        raise ReleaseStorageInputError("压缩包禁止包含绝对路径")
    if PureWindowsPath(raw_name).drive:
        raise ReleaseStorageInputError("压缩包禁止包含驱动器前缀")
    trimmed = raw_name[:-1] if is_dir else raw_name
    if not trimmed:
        raise ReleaseStorageInputError("压缩包条目路径为空")
    parts = trimmed.split("/")
    for part in parts:
        if part in {"", ".", ".."}:
            raise ReleaseStorageInputError("压缩包禁止包含路径穿越或空段")
    return "/".join(parts)


class WebsiteReleaseStorage:
    """管理官网静态构建包的校验、安全解压与相对软链原子切换。"""

    def __init__(
        self,
        root: Path | None,
        *,
        max_zip_bytes: int,
        max_extracted_bytes: int = MAX_WEBSITE_EXTRACTED_BYTES,
        max_file_count: int = MAX_WEBSITE_FILE_COUNT,
    ) -> None:
        self.root = root  # 允许为 None，待实际写操作时再校验并报不可用
        self.max_zip_bytes = max_zip_bytes  # 压缩包上传字节上限
        self.max_extracted_bytes = max_extracted_bytes  # 解压总字节数防线
        self.max_file_count = max_file_count  # 解压有效文件数防线

    def prepare_release(
        self,
        upload: BinaryIO,
        *,
        filename: str,
        now: datetime | None = None,
    ) -> PreparedWebsiteRelease:
        """流式暂存、全量安全校验并解压至独立版本目录，失败时彻底清理。"""
        if not filename or not filename.casefold().endswith(".zip"):
            raise ReleaseStorageInputError("仅支持 .zip 格式构建包")

        root = _ensure_writable_root(self.root)
        tmp_dir = _ensure_public_subdir(root, ".tmp")
        releases_dir = _ensure_public_subdir(root, "releases")

        zip_temp = tmp_dir / f"{uuid4().hex}.zip.tmp"
        release_path: Path | None = None
        try:
            self._stream_zip_to_temp(upload, zip_temp)
            entries = self._inspect_zip(zip_temp)
            release_dir = self._generate_release_dir_name(now)
            release_path = releases_dir / release_dir
            self._extract_entries(zip_temp, entries, release_path)
            return PreparedWebsiteRelease(release_dir=release_dir, file_count=len(entries))
        except BaseException:
            if release_path is not None:
                shutil.rmtree(release_path, ignore_errors=True)
            raise
        finally:
            try:
                zip_temp.unlink(missing_ok=True)
            except OSError:
                pass

    def activate_release(self, release_dir: str) -> None:
        """使用同目录临时相对软链原子替换 current，保证同机与容器路径兼容。"""
        root = _ensure_writable_root(self.root)
        target = f"releases/{release_dir}"
        temp_link = root / f".current-{uuid4().hex}.tmp"
        current_link = root / "current"
        try:
            os.symlink(target, temp_link)
            os.replace(temp_link, current_link)
            _fsync_directory(root)
        except OSError:
            try:
                temp_link.unlink(missing_ok=True)
            except OSError:
                pass
            raise ReleaseStorageUnavailableError("切换官网当前版本失败") from None

    def remove_release_dir(self, release_dir: str) -> None:
        """回滚时删除本次新建但未激活的官网版本目录。"""
        if self.root is None or "/" in release_dir or "\\" in release_dir or release_dir in {"", ".", ".."}:
            return
        target = Path(os.path.abspath(self.root)) / "releases" / release_dir
        shutil.rmtree(target, ignore_errors=True)

    def _stream_zip_to_temp(self, upload: BinaryIO, destination: Path) -> None:
        """将上传 zip 流式落入临时文件并校验非空与字节上限。"""
        total_bytes = 0
        try:
            with destination.open("wb") as output:
                for chunk in _iter_upload_chunks(upload):
                    total_bytes += len(chunk)
                    if total_bytes > self.max_zip_bytes:
                        raise ReleaseStorageInputError("官网构建包超过大小上限")
                    output.write(chunk)
                output.flush()
        except ReleaseStorageInputError:
            raise
        except OSError:
            raise ReleaseStorageUnavailableError("暂存官网构建包失败") from None
        if total_bytes == 0:
            raise ReleaseStorageInputError("官网构建包不能为空")

    def _inspect_zip(self, zip_path: Path) -> list[tuple[zipfile.ZipInfo, str]]:
        """解压前全量扫描归档条目，校验路径安全、后缀白名单、根 index.html 与上限。"""
        try:
            with zipfile.ZipFile(zip_path, "r") as archive:
                infos = archive.infolist()
        except (zipfile.BadZipFile, zipfile.LargeZipFile, zlib.error):
            raise ReleaseStorageInputError("无法解析为合法 zip 归档") from None
        except OSError:
            raise ReleaseStorageUnavailableError("读取暂存构建包失败") from None

        seen_files: set[str] = set()
        seen_dirs: set[str] = set()
        file_entries: list[tuple[zipfile.ZipInfo, str]] = []
        declared_total_bytes = 0
        has_root_index = False

        for info in infos:
            _validate_zip_entry_mode(info)
            is_dir = info.is_dir()
            normalized = _normalize_zip_entry_path(info.filename, is_dir=is_dir)
            if is_dir:
                if normalized in seen_dirs or normalized in seen_files:
                    raise ReleaseStorageInputError("压缩包包含重复路径")
                seen_dirs.add(normalized)
                continue

            if normalized in seen_files or normalized in seen_dirs:
                raise ReleaseStorageInputError("压缩包包含重复路径")
            seen_files.add(normalized)

            suffix = PurePosixPath(normalized).suffix.casefold()
            if suffix not in ALLOWED_WEBSITE_EXTENSIONS:
                raise ReleaseStorageInputError("压缩包包含非白名单文件后缀")

            if len(file_entries) + 1 > self.max_file_count:
                raise ReleaseStorageInputError("压缩包文件数量超过上限")
            if info.file_size < 0:
                raise ReleaseStorageInputError("压缩包条目大小异常")
            declared_total_bytes += info.file_size
            if declared_total_bytes > self.max_extracted_bytes:
                raise ReleaseStorageInputError("压缩包解压总大小超过上限")

            if normalized == "index.html":
                has_root_index = True
            file_entries.append((info, normalized))

        # 防止某普通文件路径同时作为另一文件的父目录
        for _, normalized in file_entries:
            parent = PurePosixPath(normalized).parent
            while str(parent) != ".":
                if str(parent) in seen_files:
                    raise ReleaseStorageInputError("压缩包存在文件与目录路径冲突")
                parent = parent.parent

        if not has_root_index or not file_entries:
            raise ReleaseStorageInputError("压缩包缺少根目录 index.html")
        return file_entries

    def _extract_entries(
        self,
        zip_path: Path,
        entries: list[tuple[zipfile.ZipInfo, str]],
        release_path: Path,
    ) -> None:
        """按条目流式解压并显式设置目录 0755、文件 0644，实时防御解压炸弹。"""
        try:
            release_path.mkdir(mode=0o755, exist_ok=False)
            os.chmod(release_path, 0o755)
        except OSError:
            raise ReleaseStorageUnavailableError("创建官网版本目录失败") from None

        actual_total_bytes = 0
        chmodded_dirs: set[Path] = {release_path}
        try:
            with zipfile.ZipFile(zip_path, "r") as archive:
                for info, normalized in entries:
                    destination = release_path.joinpath(*normalized.split("/"))
                    self._ensure_extracted_parents(release_path, destination.parent, chmodded_dirs)
                    try:
                        with archive.open(info, "r") as source, destination.open("wb") as output:
                            while True:
                                chunk = source.read(_STREAM_CHUNK_SIZE)
                                if not chunk:
                                    break
                                actual_total_bytes += len(chunk)
                                if actual_total_bytes > self.max_extracted_bytes:
                                    raise ReleaseStorageInputError("压缩包实际解压大小超过上限")
                                output.write(chunk)
                            output.flush()
                            os.fsync(output.fileno())
                    except (zipfile.BadZipFile, zlib.error, EOFError, RuntimeError):
                        raise ReleaseStorageInputError("压缩包内容损坏或受密码保护") from None
                    os.chmod(destination, 0o644)
        except ReleaseStorageInputError:
            raise
        except OSError:
            raise ReleaseStorageUnavailableError("写入官网静态文件失败") from None

    @staticmethod
    def _ensure_extracted_parents(
        release_root: Path,
        target_parent: Path,
        chmodded_dirs: set[Path],
    ) -> None:
        """逐级创建解压目标父目录并显式赋予 0755，避免受进程 umask 影响。"""
        if target_parent in chmodded_dirs:
            return
        relative_parts = target_parent.relative_to(release_root).parts
        current = release_root
        for part in relative_parts:
            current = current / part
            if current not in chmodded_dirs:
                current.mkdir(mode=0o755, exist_ok=True)
                os.chmod(current, 0o755)
                chmodded_dirs.add(current)

    @staticmethod
    def _generate_release_dir_name(now: datetime | None) -> str:
        """生成北京时间时间戳加短随机后缀的版本目录名。"""
        moment = datetime.now(_BEIJING) if now is None else now.astimezone(_BEIJING)
        return f"{moment.strftime('%Y%m%d-%H%M%S')}-{secrets.token_hex(3)}"


class AndroidReleaseStorage:
    """管理 Android 归档 APK 的流式暂存、不可覆盖落盘与公开 latest.json 原子更新。"""

    def __init__(self, root: Path | None, *, max_apk_bytes: int) -> None:
        self.root = root  # 允许为 None，待写操作时校验并报不可用
        self.max_apk_bytes = max_apk_bytes  # APK 上传字节上限

    def stage_apk(
        self,
        upload: BinaryIO,
        *,
        filename: str,
        expected_sha256: str,
    ) -> StagedAndroidApk:
        """流式写入 .tmp 临时文件并同步核对非空、大小上限与 SHA-256。"""
        if not filename or not filename.casefold().endswith(".apk"):
            raise ReleaseStorageInputError("仅支持 .apk 格式安装包")

        root = _ensure_writable_root(self.root)
        tmp_dir = _ensure_public_subdir(root, ".tmp")
        temp_path = tmp_dir / f"{uuid4().hex}.apk.tmp"

        size_bytes = 0
        digest = hashlib.sha256()
        try:
            with temp_path.open("wb") as output:
                for chunk in _iter_upload_chunks(upload):
                    size_bytes += len(chunk)
                    if size_bytes > self.max_apk_bytes:
                        raise ReleaseStorageInputError("APK 文件超过大小上限")
                    digest.update(chunk)
                    output.write(chunk)
                output.flush()
                os.fsync(output.fileno())
            if size_bytes == 0:
                raise ReleaseStorageInputError("APK 文件不能为空")
            actual_sha256 = digest.hexdigest()
            if actual_sha256 != expected_sha256:
                raise ReleaseStorageInputError("APK 实算 SHA-256 与声明不一致")
            return StagedAndroidApk(
                temp_path=temp_path,
                size_bytes=size_bytes,
                sha256=actual_sha256,
            )
        except ReleaseStorageInputError:
            self.cleanup_temp(temp_path)
            raise
        except OSError:
            self.cleanup_temp(temp_path)
            raise ReleaseStorageUnavailableError("暂存 APK 文件失败") from None

    def commit_apk(self, staged: StagedAndroidApk, *, file_name: str) -> Path:
        """以 os.link + os.unlink 不可覆盖落位正式 APK，并显式设权 0644。"""
        if not file_name or "/" in file_name or "\\" in file_name or file_name in {".", ".."}:
            raise ReleaseStorageInputError("目标 APK 文件名非法")
        root = _ensure_writable_root(self.root)
        final_path = root / file_name
        try:
            os.link(staged.temp_path, final_path)
        except FileExistsError:
            raise ReleaseStorageConflictError("目标 APK 文件已存在") from None
        except OSError:
            raise ReleaseStorageUnavailableError("落位正式 APK 文件失败") from None

        try:
            os.unlink(staged.temp_path)
            os.chmod(final_path, 0o644)
            with final_path.open("rb") as committed:
                os.fsync(committed.fileno())
            _fsync_directory(root)
        except OSError:
            self.remove_newly_committed_apk(final_path)
            self.cleanup_temp(staged.temp_path)
            raise ReleaseStorageUnavailableError("设置正式 APK 权限或刷盘失败") from None
        return final_path

    def write_latest_manifest(
        self,
        *,
        version: str,
        version_code: int,
        size_bytes: int,
        sha256: str,
        package_id: int,
        apk_url: str,
        released_at: datetime,
        notes: list[str],
    ) -> Path:
        """通过同目录临时文件原子替换公开 latest.json，不包含任何内部管理字段。"""
        root = _ensure_writable_root(self.root)
        payload = {
            "version": version,
            "versionCode": version_code,
            "sizeBytes": size_bytes,
            "sha256": sha256,
            "packageId": package_id,
            "apkUrl": apk_url,
            "releasedAt": format_beijing_datetime(released_at),
            "notes": notes,
        }
        encoded = (json.dumps(payload, ensure_ascii=False, indent=2) + "\n").encode("utf-8")
        temp_path = root / f".latest-{uuid4().hex}.json.tmp"
        latest_path = root / "latest.json"
        try:
            with temp_path.open("wb") as output:
                output.write(encoded)
                output.flush()
                os.fsync(output.fileno())
            os.chmod(temp_path, 0o644)
            os.replace(temp_path, latest_path)
            _fsync_directory(root)
        except OSError:
            self.cleanup_temp(temp_path)
            raise ReleaseStorageUnavailableError("更新 latest.json 失败") from None
        return latest_path

    @staticmethod
    def cleanup_temp(temp_path: Path | None) -> None:
        """清理本次上传产生的临时文件，忽略缺失或清理异常。"""
        if temp_path is None:
            return
        try:
            temp_path.unlink(missing_ok=True)
        except OSError:
            pass

    @staticmethod
    def remove_newly_committed_apk(final_path: Path | None) -> None:
        """仅用于本次事务回滚时清理刚落位的新 APK，绝不用于冲突场景。"""
        if final_path is None:
            return
        try:
            final_path.unlink(missing_ok=True)
        except OSError:
            pass
