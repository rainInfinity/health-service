"""验证头像受控键、独占写入及符号链接竞态下的文件边界。"""

import os
from pathlib import Path
from uuid import UUID

import pytest

from health_service.infrastructure.storage.avatars import AvatarStorage
from health_service.infrastructure.storage.local import (
    InvalidStorageKey,
    StorageError,
    StorageFileNotFound,
)


_KEY = "7/0123456789abcdef0123456789abcdef.jpg"


def test_unique_server_keys_write_read_and_remove_actual_content(tmp_path):
    """同一用户连续写入互不覆盖，读取和清理真实字节而非只断言键格式。"""
    storage = AvatarStorage(tmp_path / "avatars")
    first = storage.save(user_id=7, content=b"first-jpeg")
    second = storage.save(user_id=7, content=b"second-jpeg")
    assert first.storage_key != second.storage_key
    assert first.size_bytes == len(b"first-jpeg")
    for stored, expected in ((first, b"first-jpeg"), (second, b"second-jpeg")):
        user_part, filename = stored.storage_key.split("/")
        assert user_part == "7"
        assert UUID(hex=filename[:-4]).hex == filename[:-4]
        assert filename.endswith(".jpg")
        with storage.open(stored.storage_key) as image:
            assert image.read() == expected
    storage.delete(first.storage_key)
    storage.delete(first.storage_key)
    with pytest.raises(StorageFileNotFound):
        storage.open(first.storage_key)
    with storage.open(second.storage_key) as image:
        assert image.read() == b"second-jpeg"


@pytest.mark.parametrize("key", [
    "../secret.jpg", "/etc/passwd", "C:\\secret.jpg", "7/../secret.jpg",
    "7//photo.jpg", "7/not-a-uuid.jpg", "0/0123456789abcdef0123456789abcdef.jpg",
    "7/0123456789abcdef0123456789abcdef.png",
])
def test_rejects_noncanonical_or_outside_keys_for_read_and_delete(tmp_path, key):
    """路径穿越及非服务端键不能进入读取或删除系统调用。"""
    storage = AvatarStorage(tmp_path / "avatars")
    outside = tmp_path / "secret.jpg"
    outside.write_bytes(b"private-outside")
    with pytest.raises(InvalidStorageKey):
        storage.open(key)
    with pytest.raises(InvalidStorageKey):
        storage.delete(key)
    assert outside.read_bytes() == b"private-outside"


def test_file_symlinks_cannot_expose_or_delete_external_target(tmp_path):
    """末级文件链接不能读取外部字节，也不能清理外部目标。"""
    storage = AvatarStorage(tmp_path / "avatars")
    outside = tmp_path / "external.jpg"
    outside.write_bytes(b"external-secret")
    (storage.root / "7").mkdir()
    (storage.root / _KEY).symlink_to(outside)
    with pytest.raises(StorageError):
        storage.open(_KEY)
    with pytest.raises(StorageError):
        storage.delete(_KEY)
    assert outside.read_bytes() == b"external-secret"


@pytest.mark.parametrize("operation", ["read", "write", "delete"])
def test_user_directory_link_cannot_escape_for_any_operation(tmp_path, operation):
    """用户目录链接同时阻止读、写和删除，外部目录内容不变。"""
    storage = AvatarStorage(tmp_path / "avatars")
    outside = tmp_path / "outside"
    outside.mkdir()
    target = outside / Path(_KEY).name
    target.write_bytes(b"external-secret")
    (storage.root / "7").symlink_to(outside, target_is_directory=True)
    with pytest.raises(StorageError):
        _operate(storage, operation)
    assert target.read_bytes() == b"external-secret"
    assert list(outside.iterdir()) == [target]


def _operate(storage, operation):
    """对同一受控键执行真实存储动作。"""
    if operation == "read":
        with storage.open(_KEY) as image:
            return image.read()
    if operation == "write":
        return storage.save(user_id=7, content=b"new-inside")
    storage.delete(_KEY)
    return None


@pytest.mark.parametrize("operation", ["read", "write", "delete"])
def test_directory_swap_after_open_never_follows_replacement_link(
    tmp_path, monkeypatch, operation
):
    """在用户目录打开后精确替换为外部链接，后续动作仍只使用原目录描述符。"""
    storage = AvatarStorage(tmp_path / "avatars")
    (storage.root / "7").mkdir()
    (storage.root / _KEY).write_bytes(b"inside-image")
    outside = tmp_path / "outside"
    outside.mkdir()
    target = outside / Path(_KEY).name
    target.write_bytes(b"external-secret")
    real_open = os.open
    swapped = False

    def swap_user_directory(path, flags, *args, **kwargs):
        """让目录替换发生在取得描述符后、真正文件操作前。"""
        nonlocal swapped
        descriptor = real_open(path, flags, *args, **kwargs)
        if path == "7" and flags & os.O_DIRECTORY and not swapped:
            swapped = True
            (storage.root / "7").rename(storage.root / "retired")
            (storage.root / "7").symlink_to(outside, target_is_directory=True)
        return descriptor

    monkeypatch.setattr(os, "open", swap_user_directory)
    result = _operate(storage, operation)
    assert swapped
    assert target.read_bytes() == b"external-secret"
    assert list(outside.iterdir()) == [target]
    if operation == "read":
        assert result == b"inside-image"
    elif operation == "write":
        assert (storage.root / "retired" / Path(result.storage_key).name).read_bytes() == b"new-inside"
    else:
        assert not (storage.root / "retired" / Path(_KEY).name).exists()


@pytest.mark.parametrize("operation", ["read", "write", "delete"])
def test_replacing_root_with_symlink_is_rejected(tmp_path, operation):
    """根目录自身在适配器初始化后被替换，也不能重新跟随外部目标。"""
    storage = AvatarStorage(tmp_path / "avatars")
    outside = tmp_path / "outside"
    (outside / "7").mkdir(parents=True)
    external = outside / _KEY
    external.write_bytes(b"external-secret")
    storage.root.rename(tmp_path / "retired-root")
    storage.root.symlink_to(outside, target_is_directory=True)
    with pytest.raises(StorageError):
        _operate(storage, operation)
    assert external.read_bytes() == b"external-secret"
    with pytest.raises(StorageError):
        AvatarStorage(storage.root)


def test_write_failure_removes_only_partial_new_file(tmp_path, monkeypatch):
    """完整落盘失败不保留半文件，也不碰已有头像。"""
    storage = AvatarStorage(tmp_path / "avatars")
    old = storage.save(user_id=7, content=b"old-image")

    def fail_sync(descriptor):
        """模拟文件写入后的磁盘故障。"""
        raise OSError("private-disk-path")

    monkeypatch.setattr(os, "fsync", fail_sync)
    with pytest.raises(StorageError, match="^头像写入失败$"):
        storage.save(user_id=7, content=b"partial-image")
    assert list((storage.root / "7").iterdir()) == [storage.root / old.storage_key]
    with storage.open(old.storage_key) as image:
        assert image.read() == b"old-image"


def test_uuid_collision_cannot_overwrite_or_remove_existing_file(tmp_path, monkeypatch):
    """即使服务端唯一键碰撞，独占写入也保留既有文件。"""
    storage = AvatarStorage(tmp_path / "avatars")
    monkeypatch.setattr(
        "health_service.infrastructure.storage.avatars.uuid4",
        lambda: UUID(hex="0123456789abcdef0123456789abcdef"),
    )
    first = storage.save(user_id=7, content=b"old-image")
    with pytest.raises(StorageError):
        storage.save(user_id=7, content=b"replacement")
    with storage.open(first.storage_key) as image:
        assert image.read() == b"old-image"


def test_open_handle_remains_valid_after_unlink(tmp_path):
    """FileResponse 使用的已打开句柄不受之后成功替换清理影响。"""
    storage = AvatarStorage(tmp_path / "avatars")
    stored = storage.save(user_id=7, content=b"inflight-image")
    with storage.open(stored.storage_key) as image:
        storage.delete(stored.storage_key)
        assert image.read() == b"inflight-image"
