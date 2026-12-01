"""以目录描述符隔离头像文件，避免校验后路径被符号链接替换。"""

import os
import stat
from contextlib import contextmanager
from pathlib import Path
from typing import BinaryIO
from uuid import UUID, uuid4

from health_service.infrastructure.storage.local import (
    InvalidStorageKey,
    LocalFileStorage,
    StorageError,
    StorageFileNotFound,
    StoredFile,
)

_DIRECTORY_FLAGS = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW


class AvatarStorage:
    """管理独立根目录中的服务端头像键，不接收客户端文件名。"""

    def __init__(self, root: Path) -> None:
        """创建根目录时也逐层禁止链接，不先 resolve 后信任可能被替换的目标。"""
        self.root = Path(os.path.abspath(root))
        try:
            with self._root_directory(create=True):
                pass
        except OSError:
            raise StorageError("头像目录不可用") from None

    @contextmanager
    def _root_directory(self, *, create: bool = False):
        """逐层禁止跟随链接地打开根目录，抵抗操作期间的目录替换。"""
        descriptor = os.open(self.root.anchor, _DIRECTORY_FLAGS)
        try:
            for component in self.root.parts[1:]:
                if create:
                    try:
                        os.mkdir(component, mode=0o700, dir_fd=descriptor)
                    except FileExistsError:
                        pass
                child = os.open(component, _DIRECTORY_FLAGS, dir_fd=descriptor)
                os.close(descriptor)
                descriptor = child
            yield descriptor
        finally:
            os.close(descriptor)

    @contextmanager
    def _user_directory(self, user_part: str, *, create: bool = False):
        """相对固定根描述符打开用户目录，后续读写删不再解析完整路径。"""
        with self._root_directory() as root:
            if create:
                try:
                    os.mkdir(user_part, mode=0o700, dir_fd=root)
                except FileExistsError:
                    pass
            descriptor = os.open(user_part, _DIRECTORY_FLAGS, dir_fd=root)
            try:
                yield descriptor
            finally:
                os.close(descriptor)

    @staticmethod
    def _key_parts(storage_key: str) -> tuple[str, str]:
        """复用相对键边界规则，并仅接受服务端用户 ID 和 UUID 布局。"""
        parts = LocalFileStorage._safe_parts(storage_key)
        if len(parts) != 2:
            raise InvalidStorageKey("头像存储键无效")
        user_part, filename = parts
        if not user_part.isascii() or not user_part.isdecimal() or user_part.startswith("0"):
            raise InvalidStorageKey("头像存储键无效")
        token = filename.removesuffix(".jpg")
        try:
            if filename != f"{token}.jpg" or len(token) != 32 or UUID(hex=token).hex != token:
                raise ValueError
        except ValueError:
            raise InvalidStorageKey("头像存储键无效") from None
        return user_part, filename

    def save(self, *, user_id: int, content: bytes) -> StoredFile:
        """独占写入唯一头像；失败仅清理本次创建的文件。"""
        if type(user_id) is not int or user_id <= 0:
            raise InvalidStorageKey("头像存储键无效")
        user_part, filename = str(user_id), f"{uuid4().hex}.jpg"
        try:
            with self._user_directory(user_part, create=True) as directory:
                descriptor = os.open(
                    filename,
                    os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW,
                    0o600,
                    dir_fd=directory,
                )
                try:
                    with os.fdopen(descriptor, "wb") as output:
                        output.write(content)
                        output.flush()
                        os.fsync(output.fileno())
                except BaseException:
                    try:
                        os.unlink(filename, dir_fd=directory)
                    except OSError:
                        pass
                    raise
        except OSError:
            raise StorageError("头像写入失败") from None
        return StoredFile(storage_key=f"{user_part}/{filename}", size_bytes=len(content))

    def open(self, storage_key: str) -> BinaryIO:
        """返回已打开的普通文件，调用方负责关闭；不向 FileResponse 传递路径。"""
        user_part, filename = self._key_parts(storage_key)
        try:
            with self._user_directory(user_part) as directory:
                descriptor = os.open(
                    filename, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=directory
                )
                try:
                    if not stat.S_ISREG(os.fstat(descriptor).st_mode):
                        raise InvalidStorageKey("头像存储键无效")
                    return os.fdopen(descriptor, "rb")
                except BaseException:
                    os.close(descriptor)
                    raise
        except FileNotFoundError:
            raise StorageFileNotFound("头像不存在") from None
        except OSError:
            raise StorageError("头像读取失败") from None

    def delete(self, storage_key: str) -> None:
        """通过固定目录描述符清理普通文件，缺失视为已删除。"""
        user_part, filename = self._key_parts(storage_key)
        try:
            with self._user_directory(user_part) as directory:
                metadata = os.stat(filename, dir_fd=directory, follow_symlinks=False)
                if not stat.S_ISREG(metadata.st_mode):
                    raise InvalidStorageKey("头像存储键无效")
                os.unlink(filename, dir_fd=directory)
        except FileNotFoundError:
            return
        except OSError:
            raise StorageError("头像清理失败") from None
