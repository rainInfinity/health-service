"""编排本人头像的准备、用户行锁切换与提交后安全清理。"""

import logging
from functools import partial
from pathlib import Path
from typing import BinaryIO

from django.conf import settings
from django.contrib.auth import get_user_model
from django.core.files.uploadedfile import UploadedFile
from django.db import transaction
from ninja_jwt.exceptions import InvalidToken

from health_service.application.avatar_exceptions import AvatarNotFound
from health_service.infrastructure.auth.versions import require_account_version
from health_service.infrastructure.images.avatars import encode_avatar
from health_service.infrastructure.storage.avatars import AvatarStorage
from health_service.infrastructure.storage.local import StorageFileNotFound

logger = logging.getLogger(__name__)


def _storage() -> AvatarStorage:
    """按当前部署配置创建独立头像存储适配器。"""
    return AvatarStorage(Path(settings.AVATAR_ROOT))


def _cleanup(storage: AvatarStorage, storage_key: str | None, *, user_id: int) -> None:
    """尽力清理实际替换的键，失败只记录不含路径或异常内容的诊断。"""
    if storage_key is None:
        return
    try:
        storage.delete(storage_key)
    except Exception:
        logger.warning(
            "头像文件清理失败", extra={"event": "avatar.cleanup_failed", "userId": user_id}
        )


def upload_avatar(*, user_id: int, auth_version: int, upload: UploadedFile) -> None:
    """先准备唯一新图，再锁住当前账号重检认证版本并切换引用。"""
    content = encode_avatar(
        upload,
        max_bytes=settings.AVATAR_MAX_UPLOAD_BYTES,
        max_pixels=settings.AVATAR_MAX_PIXELS,
    )
    storage = _storage()
    new_key = storage.save(user_id=user_id, content=content).storage_key
    try:
        # 明确禁止被外层事务包裹，避免外层回滚后遗留已发布的新文件。
        with transaction.atomic(durable=True):
            user_model = get_user_model()
            try:
                user = user_model.objects.select_for_update().get(pk=user_id)
            except user_model.DoesNotExist:
                raise InvalidToken() from None
            require_account_version(user, auth_version)
            old_key = user.avatar_storage_key
            user.avatar_storage_key = new_key
            user.save(update_fields={"avatar_storage_key"})
            transaction.on_commit(partial(_cleanup, storage, old_key, user_id=user_id))
    except BaseException:
        _cleanup(storage, new_key, user_id=user_id)
        raise


def delete_avatar(*, user_id: int, auth_version: int) -> None:
    """按同一用户行锁清空引用，提交后移除旧图，重复删除不改审计时间。"""
    storage = _storage()
    with transaction.atomic(durable=True):
        user_model = get_user_model()
        try:
            user = user_model.objects.select_for_update().get(pk=user_id)
        except user_model.DoesNotExist:
            raise InvalidToken() from None
        require_account_version(user, auth_version)
        old_key = user.avatar_storage_key
        if old_key is None:
            return
        user.avatar_storage_key = None
        user.save(update_fields={"avatar_storage_key"})
        transaction.on_commit(partial(_cleanup, storage, old_key, user_id=user_id))


def open_avatar(*, user_id: int) -> BinaryIO:
    """打开本人当前图片；若读取恰遇替换，则重读一次引用避免旧键竞态。"""
    user_model = get_user_model()
    storage = None
    for _attempt in range(2):
        key = (
            user_model.objects.filter(pk=user_id)
            .values_list("avatar_storage_key", flat=True)
            .first()
        )
        if key is None:
            raise AvatarNotFound("头像不存在")
        if storage is None:
            storage = _storage()
        try:
            return storage.open(key)
        except StorageFileNotFound:
            continue
    raise AvatarNotFound("头像不存在")
