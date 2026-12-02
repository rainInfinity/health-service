# Tasks

## 1. 配置与数据模型

- [x] 1.1 在 `packages/health-service/src/config/settings.py` 新增可选发布根目录配置（`WEBSITE_DEPLOY_ROOT`、`ANDROID_RELEASE_ROOT`，未设置或为空时为 `None`，相对路径按仓库根目录解析）和上传字节上限配置（`WEBSITE_ZIP_MAX_BYTES` 默认 `20971520`、`ANDROID_APK_MAX_BYTES` 默认 `209715200`），同步更新 `.env.template`（默认指向 `var/website`、`var/releases/android`）；通过单元测试验证未配置允许启动、相对路径解析与非法字节上限启动报错。
- [x] 1.2 在 `packages/health-service/src/health_service/models/releases.py`（并在 `models/__init__.py` 导出）新增 `AndroidRelease`（`health_android_release`）与 `WebsiteDeployment`（`health_website_deployment`）模型及对应数据库迁移，包含唯一与合法性检查约束；执行 `makemigrations --check --dry-run`、`migrate` 及 `tests/integration/models/test_release_models.py` 验证约束生效且无未提交迁移，并同步更新 `docs/architecture/database-design.md`。

## 2. 发布存储适配器

- [x] 2.1 在 `packages/health-service/src/health_service/infrastructure/storage/releases.py` 实现官网发布存储：校验 `.zip` 大小与归档内容（根 `index.html`、拒绝绝对路径/驱动器前缀/反斜杠/`..`/重复路径/符号链接与非普通文件、15 种静态白名单后缀、解压总大小 `<= 100 MiB` 与文件数 `<= 2000`）、解压至 `releases/<timestamp>-<shortId>/`、显式设权 `0755`/`0644` 及相对路径软链原子替换 `current`；在 `tests/unit/test_release_storage.py` 覆盖所有安全拒绝、权限与原子切换场景。
- [x] 2.2 在 `packages/health-service/src/health_service/infrastructure/storage/releases.py` 实现 Android 发布存储：流式写入 `.tmp/` 并校验非空、大小上限与 `sha256`、`os.link` + `os.unlink` 不可覆盖落位 `xinmu-<version>.apk`（`0644` + `fsync`）、同目录临时文件 `os.replace` 原子更新公开 `latest.json`（不含内部字段、相对 `apkUrl`、北京时间 `releasedAt`），以及目录未配置/不可写时的失败保护与异常清理；在 `tests/unit/test_release_storage.py` 补全对应单元测试。

## 3. 持久化、应用用例与异常处理

- [x] 3.1 新增 `schemas/internal/releases.py`、`infrastructure/persistence/releases.py` 与 `application/release_exceptions.py`，实现发布记录创建、最大 `versionCode` 查询、倒序分页查询及 PostgreSQL 事务级咨询锁（`pg_advisory_xact_lock`）辅助函数；在 `api/exceptions.py` 注册 `ReleaseInputInvalid -> 422`、`ReleaseConflict -> 409`、`ReleaseStorageUnavailable -> 500` 映射；通过持久化与异常映射测试验证。
- [x] 3.2 在 `packages/health-service/src/health_service/application/releases.py` 实现 `deploy_website`、`publish_android_release` 与 `list_android_releases` 用例：完成严格字段解析（`version`、`versionCode`、`packageId`、`sha256`、`notes` 规范化与上限校验）、并发串行化落盘与写库、失败回滚清理已有文件不被污染的保护，并在 `tests/integration/releases/test_release_publishing.py` 验证并发发布、版本冲突及回滚清理。

## 4. 管理端 API 与契约

- [x] 4.1 新增 `schemas/requests/releases.py`、`schemas/responses/releases.py` 与 `api/v1/releases.py` 并在 `config/urls.py` 挂载路由，实现 `POST /api/v1/manager/website/deploy`、`POST /api/v1/manager/releases/android`（同步线程内严格 `MultiPartParser` 校验，拒绝未知与重复字段并声明 `openapi_extra`）与 `GET /api/v1/manager/releases/android`（严格分页查询参数），复用 `ChannelAccessAuth`、`require_manager_channel`、`BeijingDateTime` 与统一 JSON 封套；在 `tests/integration/api/test_releases.py` 覆盖鉴权（401/403）、严格表单与查询校验（422）、冲突（409）、未配置目录（500）、成功响应（201/200）及 OpenAPI 契约。

## 5. 本机 Docker Nginx 配置与运维文档

- [x] 5.1 新增 `deploy/nginx/website-static.conf`（与生产同构的 `8080` 静态站点配置，区分 `/index.html`、`latest.json` 的 `no-cache` 与 `/releases/android/` 的 `immutable`），并在 `docs/development/environment.md` 与 `docs/development/operations.md` 补充本机 Docker `nginx:1.27-alpine`（`health-service-website-nginx`，`127.0.0.1:8080`）、`frpc-desktop` TCP 隧道及公网 Nginx 上传放宽与 APK 缓存配置说明；执行 `nginx -t`（容器内）验证配置语法合法。
- [x] 5.2 配置本机 `.env`（写入 `WEBSITE_DEPLOY_ROOT=var/website`、`ANDROID_RELEASE_ROOT=var/releases/android`）、初始化 `var/website` 与 `var/releases/android` 目录并启动本机 `health-service-website-nginx` 容器（`127.0.0.1:8080`）；验证容器健康运行且 `var/` 下的运行时文件未被 Git 跟踪。

## 6. 端到端集成验证

- [x] 6.1 运行定向及全量受影响 `pytest --reuse-db` 回归与 `ruff check`，确认所有新增及关联测试全部通过且无 lint 错误。
- [x] 6.2 启动本机 Web 服务与 `health-service-website-nginx` 容器，使用管理账号完成真实 HTTP 上传官网 `.zip`、发布 Android `.apk`、查询发布历史，并通过 `http://127.0.0.1:8080/`、`/releases/android/latest.json` 与 `/releases/android/xinmu-<version>.apk` 校验静态托管内容、SHA-256 与 `Cache-Control` 响应头，验证后清理一次性测试数据。
