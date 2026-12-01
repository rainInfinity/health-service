"""验证头像引用事务、认证复核、失败回收与真实用户行锁并发。"""

from concurrent.futures import ThreadPoolExecutor
from io import BytesIO
from threading import Barrier, Event, Lock

import pytest
from django.contrib.auth import get_user_model
from django.core.files.uploadedfile import SimpleUploadedFile
from django.db import DatabaseError, close_old_connections, connection, connections
from django.utils import timezone
from PIL import Image
from ninja_jwt.exceptions import InvalidToken

from health_service.application import avatars
from health_service.application.avatar_exceptions import AvatarInputInvalid, AvatarNotFound
from health_service.infrastructure.storage.avatars import AvatarStorage

from tests.log_records import parse_console_records

pytestmark = pytest.mark.django_db(transaction=True)


@pytest.fixture
def avatar_root(settings, tmp_path):
    """为数据库集成测试隔离头像根目录及资源限制。"""
    settings.AVATAR_ROOT = tmp_path / "avatars"
    settings.AVATAR_MAX_UPLOAD_BYTES = 5242880
    settings.AVATAR_MAX_PIXELS = 16000000
    return settings.AVATAR_ROOT


def _upload(color="red", name="avatar.png"):
    """构造真实静态 PNG，客户端名称不参与受控键。"""
    output = BytesIO()
    Image.new("RGB", (16, 8), color).save(output, format="PNG")
    return SimpleUploadedFile(name, output.getvalue(), content_type="application/octet-stream")


def _account_with_avatar():
    """创建已有可读取头像的测试账号。"""
    user = get_user_model().objects.create_user(username="avatar-owner", password="test-password")
    avatars.upload_avatar(user_id=user.pk, auth_version=0, upload=_upload())
    user.refresh_from_db()
    return user


def _files(root):
    """返回真实落盘头像集合，忽略允许保留的空目录。"""
    return set(root.rglob("*.jpg"))


def _assert_current_image(user, expected_color):
    """通过应用消费者接口解码当前图片并核对实际颜色。"""
    with avatars.open_avatar(user_id=user.pk) as image_file:
        with Image.open(image_file) as image:
            image.load()
            assert image.format == "JPEG"
            assert image.size == (16, 8)
            pixel = image.getpixel((8, 4))
            index = {"red": 0, "green": 1, "blue": 2}[expected_color]
            assert pixel[index] >= (110 if expected_color == "green" else 240)
            assert pixel[index] > max(value for i, value in enumerate(pixel) if i != index)


def _worker(operation):
    """为并发动作使用独立 PostgreSQL 连接并确保在线程结束时释放。"""
    close_old_connections()
    try:
        return operation()
    finally:
        connections.close_all()


def test_upload_replace_and_idempotent_delete_have_real_file_lifecycle(avatar_root):
    """新图成为当前图后旧文件消失，重复删除返回成功且不改审计时间。"""
    user = _account_with_avatar()
    old_key, old_updated_at = user.avatar_storage_key, user.updated_at
    avatars.upload_avatar(
        user_id=user.pk, auth_version=0, upload=_upload("blue", "../../outside.png")
    )
    user.refresh_from_db()
    assert user.avatar_storage_key != old_key
    assert user.avatar_storage_key.startswith(f"{user.pk}/")
    assert "outside" not in user.avatar_storage_key
    assert user.updated_at > old_updated_at
    assert _files(avatar_root) == {avatar_root / user.avatar_storage_key}
    _assert_current_image(user, "blue")
    avatars.delete_avatar(user_id=user.pk, auth_version=0)
    user.refresh_from_db()
    assert user.avatar_storage_key is None
    deleted_at = user.updated_at
    avatars.delete_avatar(user_id=user.pk, auth_version=0)
    user.refresh_from_db()
    assert user.updated_at == deleted_at
    assert _files(avatar_root) == set()
    with pytest.raises(AvatarNotFound):
        avatars.open_avatar(user_id=user.pk)


def test_invalid_image_preserves_old_reference_and_file(avatar_root):
    """格式伪装失败不改引用、审计时间或旧图。"""
    user = _account_with_avatar()
    key, updated_at = user.avatar_storage_key, user.updated_at
    with pytest.raises(AvatarInputInvalid):
        avatars.upload_avatar(
            user_id=user.pk,
            auth_version=0,
            upload=SimpleUploadedFile("avatar.jpg", b"<svg>private</svg>"),
        )
    user.refresh_from_db()
    assert (user.avatar_storage_key, user.updated_at) == (key, updated_at)
    assert _files(avatar_root) == {avatar_root / key}
    _assert_current_image(user, "red")


def test_database_reference_failure_rolls_back_and_removes_new_file(avatar_root):
    """数据库真实触发器拒绝引用更新时，旧图不变且新图被回收。"""
    user = _account_with_avatar()
    old_key = user.avatar_storage_key
    with connection.cursor() as cursor:
        cursor.execute("""
            CREATE FUNCTION test_avatar_reject_update() RETURNS trigger AS $$
            BEGIN
                RAISE EXCEPTION 'avatar reference rejected';
            END;
            $$ LANGUAGE plpgsql;
        """)
        cursor.execute("""
            CREATE TRIGGER test_avatar_reject_update
            BEFORE UPDATE OF avatar_storage_key ON health_user
            FOR EACH ROW EXECUTE FUNCTION test_avatar_reject_update();
        """)
    try:
        with pytest.raises(DatabaseError):
            avatars.upload_avatar(user_id=user.pk, auth_version=0, upload=_upload("blue"))
        with pytest.raises(DatabaseError):
            avatars.delete_avatar(user_id=user.pk, auth_version=0)
    finally:
        with connection.cursor() as cursor:
            cursor.execute("DROP TRIGGER test_avatar_reject_update ON health_user")
            cursor.execute("DROP FUNCTION test_avatar_reject_update()")
    user.refresh_from_db()
    assert user.avatar_storage_key == old_key
    assert _files(avatar_root) == {avatar_root / old_key}
    _assert_current_image(user, "red")


def test_commit_failure_also_reclaims_prepared_file(avatar_root, monkeypatch):
    """保存成功但事务提交失败时仍回收本次新图，不提前清理旧图。"""
    user = _account_with_avatar()
    old_key = user.avatar_storage_key

    def fail_commit():
        """模拟提交阶段数据库连接故障。"""
        raise DatabaseError("private-database-detail")

    with monkeypatch.context() as patch:
        patch.setattr(connection, "commit", fail_commit)
        with pytest.raises(DatabaseError):
            avatars.upload_avatar(user_id=user.pk, auth_version=0, upload=_upload("blue"))
    user.refresh_from_db()
    assert user.avatar_storage_key == old_key
    assert _files(avatar_root) == {avatar_root / old_key}
    _assert_current_image(user, "red")


@pytest.mark.parametrize("version", [True, None, "0", -1, 1])
@pytest.mark.parametrize("operation", ["upload", "delete"])
def test_mutations_recheck_strict_version_in_locked_user_row(avatar_root, version, operation):
    """不能只依赖 HTTP 入口的旧鉴权结果，错误版本不能修改当前头像。"""
    user = _account_with_avatar()
    old_key = user.avatar_storage_key
    with pytest.raises(InvalidToken):
        if operation == "upload":
            avatars.upload_avatar(user_id=user.pk, auth_version=version, upload=_upload("blue"))
        else:
            avatars.delete_avatar(user_id=user.pk, auth_version=version)
    user.refresh_from_db()
    assert user.avatar_storage_key == old_key
    assert _files(avatar_root) == {avatar_root / old_key}
    _assert_current_image(user, "red")


@pytest.mark.parametrize("field,value", [("is_active", False), ("deleted_at", "now")])
def test_locked_user_must_still_be_available(avatar_root, field, value):
    """进入用例后已停用或逻辑删除的账号不得继续更换头像。"""
    user = _account_with_avatar()
    old_key = user.avatar_storage_key
    get_user_model().objects.filter(pk=user.pk).update(
        **{field: timezone.now() if value == "now" else value}
    )
    with pytest.raises(InvalidToken):
        avatars.upload_avatar(user_id=user.pk, auth_version=0, upload=_upload("blue"))
    with pytest.raises(InvalidToken):
        avatars.delete_avatar(user_id=user.pk, auth_version=0)
    assert _files(avatar_root) == {avatar_root / old_key}


def test_version_changed_during_image_preparation_is_rechecked(avatar_root, monkeypatch):
    """新图准备期间凭据版本改变时，锁内复核拒绝并回收本次新图。"""
    user = _account_with_avatar()
    old_key = user.avatar_storage_key
    real_save = AvatarStorage.save

    def save_then_change_credentials(storage, **kwargs):
        """在磁盘写入完成和获取用户锁之间推进账号版本。"""
        stored = real_save(storage, **kwargs)
        get_user_model().objects.filter(pk=user.pk).update(auth_version=1)
        return stored

    monkeypatch.setattr(AvatarStorage, "save", save_then_change_credentials)
    with pytest.raises(InvalidToken):
        avatars.upload_avatar(user_id=user.pk, auth_version=0, upload=_upload("blue"))
    user.refresh_from_db()
    assert user.auth_version == 1
    assert user.avatar_storage_key == old_key
    assert _files(avatar_root) == {avatar_root / old_key}
    _assert_current_image(user, "red")


def test_concurrent_uploads_only_clean_the_key_each_actually_replaced(avatar_root, monkeypatch):
    """两个新文件同时准备完成后竞争用户锁，最终引用对应的文件不会误删。"""
    user = _account_with_avatar()
    old_key = user.avatar_storage_key
    ready = Barrier(2)
    created_keys = []
    real_save = AvatarStorage.save

    def save_then_rendezvous(storage, **kwargs):
        """两个请求均写完新图才开始获取用户锁。"""
        stored = real_save(storage, **kwargs)
        created_keys.append(stored.storage_key)
        ready.wait(timeout=10)
        return stored

    def upload_color(color):
        """在当前线程替换同一用户头像。"""
        avatars.upload_avatar(user_id=user.pk, auth_version=0, upload=_upload(color))

    monkeypatch.setattr(AvatarStorage, "save", save_then_rendezvous)
    with ThreadPoolExecutor(max_workers=2) as executor:
        futures = [
            executor.submit(_worker, lambda color=color: upload_color(color))
            for color in ("blue", "green")
        ]
        for future in futures:
            future.result(timeout=20)
    user.refresh_from_db()
    assert len(set(created_keys)) == 2
    assert user.avatar_storage_key in created_keys
    assert user.avatar_storage_key != old_key
    assert _files(avatar_root) == {avatar_root / user.avatar_storage_key}
    with avatars.open_avatar(user_id=user.pk) as image_file:
        with Image.open(image_file) as image:
            image.load()
            pixel = image.getpixel((8, 4))
            assert pixel[1] >= 110 or pixel[2] >= 240


@pytest.mark.parametrize("first_operation", ["upload", "delete"])
def test_concurrent_upload_delete_obey_locked_serial_order(
    avatar_root, monkeypatch, first_operation
):
    """控制两种锁顺序，上传后删除无文件、删除后上传保留最终新图。"""
    user = _account_with_avatar()
    first_locked, release_first, second_started = Event(), Event(), Event()
    first_guard = Lock()
    first_seen = False
    real_require = avatars.require_account_version

    def require_then_hold_first(locked_user, version):
        """仅暂停第一个已持有用户锁的操作，第二个必须等待同一数据库锁。"""
        nonlocal first_seen
        real_require(locked_user, version)
        with first_guard:
            hold = not first_seen
            first_seen = True
        if hold:
            first_locked.set()
            if not release_first.wait(timeout=10):
                raise AssertionError("未释放首个用户锁")

    def perform(operation, *, second=False):
        """在工作线程执行头像上传或删除。"""
        if second:
            second_started.set()
        if operation == "upload":
            avatars.upload_avatar(user_id=user.pk, auth_version=0, upload=_upload("blue"))
        else:
            avatars.delete_avatar(user_id=user.pk, auth_version=0)

    monkeypatch.setattr(avatars, "require_account_version", require_then_hold_first)
    second_operation = "delete" if first_operation == "upload" else "upload"
    with ThreadPoolExecutor(max_workers=2) as executor:
        first = executor.submit(_worker, lambda: perform(first_operation))
        try:
            assert first_locked.wait(timeout=10)
            second = executor.submit(_worker, lambda: perform(second_operation, second=True))
            assert second_started.wait(timeout=10)
        finally:
            release_first.set()
        first.result(timeout=20)
        second.result(timeout=20)
    user.refresh_from_db()
    if first_operation == "upload":
        assert user.avatar_storage_key is None
        assert _files(avatar_root) == set()
        with pytest.raises(AvatarNotFound):
            avatars.open_avatar(user_id=user.pk)
    else:
        assert _files(avatar_root) == {avatar_root / user.avatar_storage_key}
        _assert_current_image(user, "blue")


@pytest.mark.parametrize("operation", ["upload", "delete"])
def test_cleanup_failure_after_commit_is_safe_success(avatar_root, monkeypatch, capsys, operation):
    """提交后清理失败不影响主操作，也不记录路径、图片或原始异常。"""
    user = _account_with_avatar()
    old_key = user.avatar_storage_key
    real_delete = AvatarStorage.delete
    private_detail = f"{avatar_root}/private-disk-error"

    def fail_old_cleanup(storage, key):
        """仅让已被替换的旧文件清理失败。"""
        if key == old_key:
            raise OSError(private_detail)
        real_delete(storage, key)

    monkeypatch.setattr(AvatarStorage, "delete", fail_old_cleanup)
    if operation == "upload":
        avatars.upload_avatar(user_id=user.pk, auth_version=0, upload=_upload("blue"))
    else:
        avatars.delete_avatar(user_id=user.pk, auth_version=0)
    user.refresh_from_db()
    assert (avatar_root / old_key).is_file()
    output = capsys.readouterr().out
    cleanup = [record for record in parse_console_records(output) if record["event"] == "avatar.cleanup_failed"]
    assert len(cleanup) == 1
    assert cleanup[0]["level"] == "WARNING"
    assert cleanup[0]["userId"] == str(user.pk)
    assert str(avatar_root) not in output
    assert old_key not in output
    assert private_detail not in output
    if operation == "upload":
        assert user.avatar_storage_key != old_key
        _assert_current_image(user, "blue")
    else:
        assert user.avatar_storage_key is None
        with pytest.raises(AvatarNotFound):
            avatars.open_avatar(user_id=user.pk)


def test_missing_registered_file_is_not_replaced_by_default_or_another_user(avatar_root):
    """引用存在但文件缺失时仅返回未找到，不返回其他图或默认图。"""
    user = _account_with_avatar()
    (avatar_root / user.avatar_storage_key).unlink()
    with pytest.raises(AvatarNotFound):
        avatars.open_avatar(user_id=user.pk)
    without_avatar = get_user_model().objects.create_user(username="without-avatar")
    with pytest.raises(AvatarNotFound):
        avatars.open_avatar(user_id=without_avatar.pk)


def test_disk_write_failure_never_changes_current_reference(avatar_root, monkeypatch):
    """落盘失败发生在引用切换前，旧图仍能通过应用接口完整读取。"""
    user = _account_with_avatar()
    old_key, old_updated_at = user.avatar_storage_key, user.updated_at

    def fail_sync(descriptor):
        """模拟新图写入后同步磁盘失败。"""
        raise OSError("private-avatar-disk-detail")

    monkeypatch.setattr("health_service.infrastructure.storage.avatars.os.fsync", fail_sync)
    from health_service.infrastructure.storage.local import StorageError

    with pytest.raises(StorageError):
        avatars.upload_avatar(user_id=user.pk, auth_version=0, upload=_upload("blue"))
    user.refresh_from_db()
    assert (user.avatar_storage_key, user.updated_at) == (old_key, old_updated_at)
    assert _files(avatar_root) == {avatar_root / old_key}
    _assert_current_image(user, "red")


def test_read_reloads_reference_when_old_file_is_removed_during_open(avatar_root, monkeypatch):
    """读取旧引用时发生替换，可重读当前引用而非错误返回已清理旧图的 404。"""
    user = _account_with_avatar()
    old_key = user.avatar_storage_key
    real_open = AvatarStorage.open
    real_delete = AvatarStorage.delete
    replaced = False

    def replace_before_first_open(storage, key):
        """在引用查询与文件打开之间模拟另一个已提交的头像替换。"""
        nonlocal replaced
        if not replaced:
            replaced = True
            new_upload = _upload("blue")
            new_content = avatars.encode_avatar(
                new_upload, max_bytes=5242880, max_pixels=16000000
            )
            new_key = storage.save(user_id=user.pk, content=new_content).storage_key
            get_user_model().objects.filter(pk=user.pk).update(avatar_storage_key=new_key)
            real_delete(storage, old_key)
        return real_open(storage, key)

    monkeypatch.setattr(AvatarStorage, "open", replace_before_first_open)
    _assert_current_image(user, "blue")
    user.refresh_from_db()
    assert replaced
    assert user.avatar_storage_key != old_key
    assert _files(avatar_root) == {avatar_root / user.avatar_storage_key}
