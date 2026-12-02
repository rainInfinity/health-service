"""验证 Django 设置从运行环境读取配置。"""

import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

_REPOSITORY_ROOT = Path(__file__).resolve().parents[2]
_REQUIRED_SETTINGS = {
    "DJANGO_SECRET_KEY": "unit-test-secret-key",
    "DJANGO_ALLOWED_HOSTS": "localhost,127.0.0.1",
    "POSTGRES_DB": "health_service",
    "POSTGRES_USER": "health_service",
    "POSTGRES_PASSWORD": "unit-test-password",
    "POSTGRES_HOST": "database-from-file",
    "JWT_SIGNING_KEY": "unit-test-independent-jwt-signing-key",
}
_SETTINGS_SCRIPT = """
import json
import config.settings as settings

database = settings.DATABASES["default"]
print(json.dumps({
    "jwt_signing_key": settings.NINJA_JWT["SIGNING_KEY"],
    "access_token_lifetime_seconds": settings.NINJA_JWT["ACCESS_TOKEN_LIFETIME"].total_seconds(),
    "refresh_token_lifetime_seconds": settings.NINJA_JWT["REFRESH_TOKEN_LIFETIME"].total_seconds(),
    "secret_key": settings.SECRET_KEY,
    "debug": settings.DEBUG,
    "allowed_hosts": settings.ALLOWED_HOSTS,
    "database_engine": database["ENGINE"],
    "database_name": database["NAME"],
    "database_host": database["HOST"],
    "database_port": database["PORT"],
    "log_dir": str(settings.LOG_DIR),
    "task_data_root": str(settings.TASK_DATA_ROOT),
    "model_artifact_root": str(settings.MODEL_ARTIFACT_ROOT),
    "avatar_root": str(settings.AVATAR_ROOT),
    "avatar_max_upload_bytes": settings.AVATAR_MAX_UPLOAD_BYTES,
    "avatar_max_pixels": settings.AVATAR_MAX_PIXELS,
    "website_deploy_root": None if settings.WEBSITE_DEPLOY_ROOT is None else str(settings.WEBSITE_DEPLOY_ROOT),
    "android_release_root": None if settings.ANDROID_RELEASE_ROOT is None else str(settings.ANDROID_RELEASE_ROOT),
    "website_zip_max_bytes": settings.WEBSITE_ZIP_MAX_BYTES,
    "android_apk_max_bytes": settings.ANDROID_APK_MAX_BYTES,
    "account_change_attempt_limit": settings.ACCOUNT_CHANGE_ATTEMPT_LIMIT,
    "account_change_attempt_window_seconds": settings.ACCOUNT_CHANGE_ATTEMPT_WINDOW_SECONDS,
    "max_upload_bytes": settings.MAX_UPLOAD_BYTES,
    "redis_url": settings.REDIS_URL,
    "inference_stream": settings.INFERENCE_STREAM,
    "inference_group": settings.INFERENCE_GROUP,
    "inference_lease_seconds": settings.INFERENCE_LEASE_SECONDS,
    "inference_heartbeat_seconds": settings.INFERENCE_HEARTBEAT_SECONDS,
    "inference_execution_timeout_seconds": settings.INFERENCE_EXECUTION_TIMEOUT_SECONDS,
    "inference_dispatch_interval_seconds": settings.INFERENCE_DISPATCH_INTERVAL_SECONDS,
    "inference_max_attempts": settings.INFERENCE_MAX_ATTEMPTS,
    "inference_poll_milliseconds": settings.INFERENCE_POLL_MILLISECONDS,
}))
"""


def _isolated_project(tmp_path: Path) -> Path:
    """复制配置模块到临时项目，避免触碰仓库中的本地 .env。"""
    project_root = tmp_path / "project"
    config_dir = project_root / "packages" / "health-service" / "src" / "config"
    config_dir.mkdir(parents=True)
    (config_dir / "__init__.py").write_text("", encoding="utf-8")
    shutil.copyfile(
        _REPOSITORY_ROOT / "packages/health-service/src/config/settings.py",
        config_dir / "settings.py",
    )
    return project_root


def _dotenv_content(values: dict[str, str]) -> str:
    """将环境变量映射序列化为 dotenv 文本。"""
    return "".join(f"{key}={value}\n" for key, value in values.items())


def _run_settings(
    project_root: Path,
    working_directory: Path,
    process_settings: dict[str, str] | None = None,
) -> subprocess.CompletedProcess[str]:
    """在隔离进程中加载临时项目设置。"""
    environment = {
        key: value
        for key, value in os.environ.items()
        if not key.startswith(("DJANGO_", "POSTGRES_"))
        and key
        not in {
            "LOG_DIR",
            "JWT_SIGNING_KEY",
            "JWT_ACCESS_TOKEN_LIFETIME_SECONDS",
            "JWT_REFRESH_TOKEN_LIFETIME_SECONDS",
            "TASK_DATA_ROOT",
            "MODEL_ARTIFACT_ROOT",
            "AVATAR_ROOT",
            "AVATAR_MAX_UPLOAD_BYTES",
            "AVATAR_MAX_PIXELS",
            "WEBSITE_DEPLOY_ROOT",
            "ANDROID_RELEASE_ROOT",
            "WEBSITE_ZIP_MAX_BYTES",
            "ANDROID_APK_MAX_BYTES",
            "ACCOUNT_CHANGE_ATTEMPT_LIMIT",
            "ACCOUNT_CHANGE_ATTEMPT_WINDOW_SECONDS",
            "MAX_UPLOAD_BYTES",
            "REDIS_URL",
            "INFERENCE_STREAM",
            "INFERENCE_GROUP",
            "INFERENCE_LEASE_SECONDS",
            "INFERENCE_HEARTBEAT_SECONDS",
            "INFERENCE_EXECUTION_TIMEOUT_SECONDS",
            "INFERENCE_DISPATCH_INTERVAL_SECONDS",
            "INFERENCE_MAX_ATTEMPTS",
            "INFERENCE_POLL_MILLISECONDS",
        }
    }
    for name in ("PYTHONHOME", "PYTHONSTARTUP", "PYTHONINSPECT"):
        environment.pop(name, None)
    environment["PYTHONPATH"] = str(
        project_root / "packages" / "health-service" / "src"
    )
    environment.update(process_settings or {})
    return subprocess.run(
        [sys.executable, "-c", _SETTINGS_SCRIPT],
        cwd=working_directory,
        env=environment,
        capture_output=True,
        check=False,
        text=True,
    )


def _settings_output(process: subprocess.CompletedProcess[str]) -> dict[str, object]:
    """读取成功的隔离设置进程输出。"""
    assert process.returncode == 0, process.stderr
    return json.loads(process.stdout)


def test_settings_load_required_values_from_project_dotenv(tmp_path: Path):
    """验证必需设置可从项目 `.env` 加载。"""
    project_root = _isolated_project(tmp_path)
    (project_root / ".env").write_text(
        _dotenv_content({**_REQUIRED_SETTINGS, "DJANGO_DEBUG": "true", "POSTGRES_PORT": "55432"}),
        encoding="utf-8",
    )

    settings = _settings_output(_run_settings(project_root, project_root))

    assert settings["secret_key"] == _REQUIRED_SETTINGS["DJANGO_SECRET_KEY"]
    assert settings["debug"] is True
    assert settings["allowed_hosts"] == ["localhost", "127.0.0.1"]
    assert settings["database_engine"] == "django.db.backends.postgresql"
    assert settings["database_host"] == "database-from-file"
    assert settings["database_port"] == "55432"

    assert settings["jwt_signing_key"] == _REQUIRED_SETTINGS["JWT_SIGNING_KEY"]
    assert settings["access_token_lifetime_seconds"] == 604800
    assert settings["refresh_token_lifetime_seconds"] == 2592000


def test_settings_work_with_only_process_environment(tmp_path: Path):
    """验证仅使用进程环境也能加载设置。"""
    project_root = _isolated_project(tmp_path)

    settings = _settings_output(_run_settings(project_root, project_root, _REQUIRED_SETTINGS))

    assert settings["secret_key"] == _REQUIRED_SETTINGS["DJANGO_SECRET_KEY"]
    assert settings["database_engine"] == "django.db.backends.postgresql"
    assert settings["database_host"] == "database-from-file"
    assert settings["database_port"] == "5432"


def test_process_environment_overrides_dotenv(tmp_path: Path):
    """验证进程环境优先于项目 `.env`。"""
    project_root = _isolated_project(tmp_path)
    (project_root / ".env").write_text(_dotenv_content(_REQUIRED_SETTINGS), encoding="utf-8")

    settings = _settings_output(
        _run_settings(
            project_root,
            project_root,
            {
                "DJANGO_ALLOWED_HOSTS": "process.example.test",
                "POSTGRES_HOST": "database-from-process",
            },
        )
    )

    assert settings["allowed_hosts"] == ["process.example.test"]
    assert settings["database_host"] == "database-from-process"


def test_empty_required_process_value_is_not_replaced_from_dotenv(tmp_path: Path):
    """验证空进程值不会回退到 `.env`。"""
    project_root = _isolated_project(tmp_path)
    (project_root / ".env").write_text(_dotenv_content(_REQUIRED_SETTINGS), encoding="utf-8")

    process = _run_settings(project_root, project_root, {"DJANGO_SECRET_KEY": ""})

    assert process.returncode != 0
    assert "Missing required environment variable: DJANGO_SECRET_KEY" in process.stderr


def test_missing_jwt_signing_key_fails(tmp_path: Path):
    """验证独立 JWT 签名密钥缺失时 Django 明确拒绝启动。"""
    project_root = _isolated_project(tmp_path)
    required_settings = {
        name: value for name, value in _REQUIRED_SETTINGS.items() if name != "JWT_SIGNING_KEY"
    }

    process = _run_settings(project_root, project_root, required_settings)

    assert process.returncode != 0
    assert "Missing required environment variable: JWT_SIGNING_KEY" in process.stderr


def test_settings_find_project_dotenv_from_another_working_directory(tmp_path: Path):
    """验证项目 `.env` 查找不依赖当前工作目录。"""
    project_root = _isolated_project(tmp_path)
    (project_root / ".env").write_text(_dotenv_content(_REQUIRED_SETTINGS), encoding="utf-8")
    working_directory = tmp_path / "outside-project"
    working_directory.mkdir()
    (working_directory / ".env").write_text(
        _dotenv_content({**_REQUIRED_SETTINGS, "POSTGRES_HOST": "decoy-working-directory"}),
        encoding="utf-8",
    )

    settings = _settings_output(_run_settings(project_root, working_directory))

    assert settings["database_host"] == "database-from-file"


def test_member_dotenv_does_not_override_project_dotenv(tmp_path: Path):
    """验证工作区成员目录的 `.env` 不会替代仓库根配置。"""
    project_root = _isolated_project(tmp_path)
    (project_root / ".env").write_text(
        _dotenv_content({**_REQUIRED_SETTINGS, "POSTGRES_HOST": "database-from-root"}),
        encoding="utf-8",
    )
    member_root = project_root / "packages" / "health-service"
    (member_root / ".env").write_text(
        _dotenv_content({**_REQUIRED_SETTINGS, "POSTGRES_HOST": "database-from-member"}),
        encoding="utf-8",
    )

    settings = _settings_output(_run_settings(project_root, project_root))

    assert settings["database_host"] == "database-from-root"


def test_only_template_cannot_supply_required_configuration(tmp_path: Path):
    """验证 `.env.template` 不会充当运行时配置。"""
    project_root = _isolated_project(tmp_path)
    shutil.copyfile(_REPOSITORY_ROOT / ".env.template", project_root / ".env.template")

    process = _run_settings(project_root, project_root)

    assert process.returncode != 0
    assert "Missing required environment variable: DJANGO_SECRET_KEY" in process.stderr


def test_template_is_not_loaded_as_runtime_configuration(tmp_path: Path):
    """验证模板文件不会参与运行时设置加载。"""
    project_root = _isolated_project(tmp_path)
    shutil.copyfile(_REPOSITORY_ROOT / ".env.template", project_root / ".env.template")

    settings = _settings_output(_run_settings(project_root, project_root, _REQUIRED_SETTINGS))

    assert settings["debug"] is False


def test_log_dir_defaults_to_project_root(tmp_path: Path):
    """未设置 LOG_DIR 时使用项目根目录下的默认日志目录。"""
    project_root = _isolated_project(tmp_path)

    settings = _settings_output(_run_settings(project_root, project_root, _REQUIRED_SETTINGS))

    expected = project_root / "logs"
    assert settings["log_dir"] == str(expected)
    assert expected.is_dir()


def test_log_dir_resolves_relative_values_from_project_root(tmp_path: Path):
    """相对 LOG_DIR 从项目根目录解析，即使配置来自 .env。"""
    project_root = _isolated_project(tmp_path)
    (project_root / ".env").write_text(
        _dotenv_content({**_REQUIRED_SETTINGS, "LOG_DIR": "var/logs"}),
        encoding="utf-8",
    )

    settings = _settings_output(_run_settings(project_root, project_root))

    expected = project_root / "var" / "logs"
    assert settings["log_dir"] == str(expected)
    assert expected.is_dir()


def test_log_dir_accepts_absolute_values(tmp_path: Path):
    """绝对 LOG_DIR 保持原路径并创建目录。"""
    project_root = _isolated_project(tmp_path)
    expected = tmp_path / "absolute-logs"

    settings = _settings_output(
        _run_settings(
            project_root,
            project_root,
            {**_REQUIRED_SETTINGS, "LOG_DIR": str(expected)},
        )
    )

    assert settings["log_dir"] == str(expected)
    assert expected.is_dir()


def test_log_dir_rejects_a_file_instead_of_a_directory(tmp_path: Path):
    """日志路径无法作为目录创建时，设置加载明确失败。"""
    project_root = _isolated_project(tmp_path)
    blocked_path = tmp_path / "not-a-directory"
    blocked_path.write_text("occupied", encoding="utf-8")

    process = _run_settings(
        project_root,
        project_root,
        {**_REQUIRED_SETTINGS, "LOG_DIR": str(blocked_path)},
    )

    assert process.returncode != 0
    assert "LOG_DIR must be a writable directory" in process.stderr


def test_inference_settings_defaults_create_project_relative_roots(tmp_path: Path):
    """验证推理配置默认值及项目相对存储目录。"""
    project_root = _isolated_project(tmp_path)

    settings = _settings_output(_run_settings(project_root, project_root, _REQUIRED_SETTINGS))

    assert settings["task_data_root"] == str(project_root / "var" / "tasks")
    assert settings["model_artifact_root"] == str(project_root / "var" / "model-artifacts")
    assert (project_root / "var" / "tasks").is_dir()
    assert (project_root / "var" / "model-artifacts").is_dir()
    assert settings["max_upload_bytes"] == 52_428_800
    assert settings["redis_url"] == "redis://127.0.0.1:6379/0"
    assert settings["inference_stream"] == "health:inference"
    assert settings["inference_group"] == "health-inference"
    assert settings["inference_lease_seconds"] == 60
    assert settings["inference_heartbeat_seconds"] == 10
    assert settings["inference_execution_timeout_seconds"] == 300
    assert settings["inference_dispatch_interval_seconds"] == 30
    assert settings["inference_max_attempts"] == 3
    assert settings["inference_poll_milliseconds"] == 1000


def test_inference_process_configuration_overrides_dotenv(tmp_path: Path):
    """验证进程配置优先于同名 `.env` 配置。"""
    project_root = _isolated_project(tmp_path)
    (project_root / ".env").write_text(
        _dotenv_content({**_REQUIRED_SETTINGS, "TASK_DATA_ROOT": "from-file/tasks"}),
        encoding="utf-8",
    )
    process_root = tmp_path / "from-process"

    settings = _settings_output(
        _run_settings(
            project_root,
            project_root,
            {**_REQUIRED_SETTINGS, "TASK_DATA_ROOT": str(process_root)},
        )
    )

    assert settings["task_data_root"] == str(process_root)
    assert process_root.is_dir()


@pytest.mark.parametrize(
    ("name", "value"),
    [
        ("MAX_UPLOAD_BYTES", "0"),
        ("INFERENCE_LEASE_SECONDS", "-1"),
        ("INFERENCE_HEARTBEAT_SECONDS", "0"),
        ("INFERENCE_EXECUTION_TIMEOUT_SECONDS", "0"),
        ("INFERENCE_EXECUTION_TIMEOUT_SECONDS", "1.5"),
        ("INFERENCE_DISPATCH_INTERVAL_SECONDS", "invalid"),
        ("INFERENCE_MAX_ATTEMPTS", "0"),
        ("INFERENCE_POLL_MILLISECONDS", "0"),
    ],
)
def test_nonpositive_or_invalid_inference_integer_settings_fail(
    tmp_path: Path,
    name: str,
    value: str,
):
    """验证非法正整数配置使 Django 启动明确失败。"""
    project_root = _isolated_project(tmp_path)

    process = _run_settings(project_root, project_root, {**_REQUIRED_SETTINGS, name: value})

    assert process.returncode != 0
    assert f"{name} must be a positive integer" in process.stderr


@pytest.mark.parametrize(
    ("name", "value"),
    [
        ("REDIS_URL", ""),
        ("INFERENCE_STREAM", " "),
        ("INFERENCE_GROUP", ""),
    ],
)
def test_empty_inference_names_or_url_fail(tmp_path: Path, name: str, value: str):
    """验证队列名称和 Redis URL 不允许为空。"""
    project_root = _isolated_project(tmp_path)

    process = _run_settings(project_root, project_root, {**_REQUIRED_SETTINGS, name: value})

    assert process.returncode != 0
    assert f"{name} must not be empty" in process.stderr


def test_heartbeat_must_be_less_than_one_third_of_lease(tmp_path: Path):
    """验证心跳间隔严格小于租约时长的三分之一。"""
    project_root = _isolated_project(tmp_path)

    process = _run_settings(
        project_root,
        project_root,
        {
            **_REQUIRED_SETTINGS,
            "INFERENCE_LEASE_SECONDS": "60",
            "INFERENCE_HEARTBEAT_SECONDS": "20",
        },
    )

    assert process.returncode != 0
    assert "less than one third" in process.stderr


@pytest.mark.parametrize(
    ("name", "field"),
    [
        ("JWT_ACCESS_TOKEN_LIFETIME_SECONDS", "access_token_lifetime_seconds"),
        ("JWT_REFRESH_TOKEN_LIFETIME_SECONDS", "refresh_token_lifetime_seconds"),
    ],
)
def test_token_lifetimes_load_independently_and_process_overrides_file(tmp_path, name, field):
    """独立的 Token 期限沿用 dotenv 与进程优先级，不要求另一项配置。"""
    project_root = _isolated_project(tmp_path)
    (project_root / ".env").write_text(
        _dotenv_content({**_REQUIRED_SETTINGS, name: "1800"}), encoding="utf-8",
    )
    loaded = _settings_output(_run_settings(project_root, project_root))
    assert loaded[field] == 1800
    overridden = _settings_output(_run_settings(project_root, project_root, {name: "900"}))
    assert overridden[field] == 900


@pytest.mark.parametrize(
    "name", ["JWT_ACCESS_TOKEN_LIFETIME_SECONDS", "JWT_REFRESH_TOKEN_LIFETIME_SECONDS"],
)
@pytest.mark.parametrize("value", ["", "0", "-1", "1.5", "invalid"])
def test_invalid_token_lifetime_cannot_fall_back_to_file(tmp_path, name, value):
    """显式非法进程值必须失败，即使文件中存在合法期限。"""
    project_root = _isolated_project(tmp_path)
    (project_root / ".env").write_text(
        _dotenv_content({**_REQUIRED_SETTINGS, name: "1800"}), encoding="utf-8",
    )
    process = _run_settings(project_root, project_root, {name: value})
    assert process.returncode != 0
    assert f"{name} must be a positive integer" in process.stderr


@pytest.mark.parametrize("name", ["TASK_DATA_ROOT", "MODEL_ARTIFACT_ROOT", "AVATAR_ROOT"])
def test_storage_root_rejects_a_file_instead_of_a_directory(
    tmp_path: Path,
    name: str,
):
    """验证文件存储根必须是可读写目录。"""
    project_root = _isolated_project(tmp_path)
    blocked_path = tmp_path / "not-a-directory"
    blocked_path.write_text("occupied", encoding="utf-8")

    process = _run_settings(
        project_root,
        project_root,
        {**_REQUIRED_SETTINGS, name: str(blocked_path)},
    )

    assert process.returncode != 0
    assert f"{name} must be a writable directory" in process.stderr


@pytest.mark.parametrize(
    "name",
    [
        "AVATAR_MAX_UPLOAD_BYTES",
        "AVATAR_MAX_PIXELS",
        "ACCOUNT_CHANGE_ATTEMPT_LIMIT",
        "ACCOUNT_CHANGE_ATTEMPT_WINDOW_SECONDS",
    ],
)
@pytest.mark.parametrize("value", ["", "0", "-1", "1.5", "invalid"])
def test_account_settings_reject_invalid_limits(tmp_path, name, value):
    """显式非法头像或账号操作限制不能回退到文件或默认值。"""
    root = _isolated_project(tmp_path)
    (root / ".env").write_text(_dotenv_content({**_REQUIRED_SETTINGS, name: "100"}))
    result = _run_settings(root, root, {name: value})
    assert result.returncode != 0
    assert f"{name} must be a positive integer" in result.stderr


def test_avatar_root_and_account_limits_resolve_from_project(tmp_path):
    """头像默认独立存储，目录解析及进程覆盖沿用项目配置约定。"""
    root = _isolated_project(tmp_path)
    defaults = _settings_output(_run_settings(root, root, _REQUIRED_SETTINGS))
    assert defaults["avatar_root"] == str(root / "var/avatars")
    assert (root / "var/avatars").is_dir()
    assert defaults["avatar_max_upload_bytes"] == 5_242_880
    assert defaults["avatar_max_pixels"] == 16_000_000
    assert defaults["account_change_attempt_limit"] == 5
    assert defaults["account_change_attempt_window_seconds"] == 300
    values = {**_REQUIRED_SETTINGS, "AVATAR_ROOT": "private/pictures"}
    (root / ".env").write_text(_dotenv_content(values))
    configured = _settings_output(_run_settings(root, tmp_path))
    assert configured["avatar_root"] == str(root / "private/pictures")
    assert (root / "private/pictures").is_dir()
    rejected = _run_settings(root, root, {"AVATAR_ROOT": ""})
    assert rejected.returncode != 0
    assert "AVATAR_ROOT must not be empty" in rejected.stderr


def test_release_roots_are_optional_and_resolve_relative_to_project(tmp_path: Path):
    """未配置发布目录时允许启动且不创建目录；配置相对路径时按仓库根目录解析。"""
    root = _isolated_project(tmp_path)
    defaults = _settings_output(_run_settings(root, root, _REQUIRED_SETTINGS))
    assert defaults["website_deploy_root"] is None
    assert defaults["android_release_root"] is None
    assert defaults["website_zip_max_bytes"] == 20_971_520
    assert defaults["android_apk_max_bytes"] == 209_715_200

    blank = _settings_output(
        _run_settings(
            root,
            root,
            {**_REQUIRED_SETTINGS, "WEBSITE_DEPLOY_ROOT": "  ", "ANDROID_RELEASE_ROOT": ""},
        )
    )
    assert blank["website_deploy_root"] is None
    assert blank["android_release_root"] is None

    (root / ".env").write_text(
        _dotenv_content(
            {
                **_REQUIRED_SETTINGS,
                "WEBSITE_DEPLOY_ROOT": "var/website",
                "ANDROID_RELEASE_ROOT": "var/releases/android",
            }
        ),
        encoding="utf-8",
    )
    configured = _settings_output(_run_settings(root, tmp_path))
    assert configured["website_deploy_root"] == str(root / "var/website")
    assert configured["android_release_root"] == str(root / "var/releases/android")
    assert not (root / "var/website").exists()
    assert not (root / "var/releases/android").exists()

    absolute_website = tmp_path / "abs-website"
    absolute_android = tmp_path / "abs-android"
    overridden = _settings_output(
        _run_settings(
            root,
            tmp_path,
            {
                "WEBSITE_DEPLOY_ROOT": str(absolute_website),
                "ANDROID_RELEASE_ROOT": str(absolute_android),
            },
        )
    )
    assert overridden["website_deploy_root"] == str(absolute_website)
    assert overridden["android_release_root"] == str(absolute_android)


@pytest.mark.parametrize("name", ["WEBSITE_ZIP_MAX_BYTES", "ANDROID_APK_MAX_BYTES"])
@pytest.mark.parametrize("value", ["", "0", "-1", "1.5", "invalid"])
def test_release_upload_limits_reject_invalid_values(tmp_path: Path, name: str, value: str):
    """发布上传字节上限非法时在启动阶段明确失败。"""
    root = _isolated_project(tmp_path)
    (root / ".env").write_text(_dotenv_content({**_REQUIRED_SETTINGS, name: "1024"}), encoding="utf-8")
    result = _run_settings(root, root, {name: value})
    assert result.returncode != 0
    assert f"{name} must be a positive integer" in result.stderr
