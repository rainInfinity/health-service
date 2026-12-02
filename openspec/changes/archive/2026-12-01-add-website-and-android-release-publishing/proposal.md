# Proposal

## Why

当前 `health-service` 尚未提供官网静态构建产物与 Android 原生归档 APK 的受控发布入口，无法在现有 `manager` 鉴权体系下通过命令行脚本原子发布官网与原生安装包，也无法保证官网分发的 APK 与 Pushy 原生基准（`packageId`、`version`、`versionCode`、`sha256`）保持一致。需要在不经 Django 转发大文件下载、不引入 CORS 的前提下，打通服务端原子落盘与同机 Nginx 静态托管（并兼容测试期 `frpc` 内网穿透 + 本机 Docker Nginx 托管场景）。

## What Changes

- 新增管理端官网部署接口 `POST /api/v1/manager/website/deploy`，接收 `.zip` 静态构建包，校验根 `index.html`、路径安全、静态资源白名单后缀及防解压炸弹上限，解压到带时间戳与短随机标识的独立版本目录后，通过相对路径软链原子切换 `current` 并记录发布审计。
- 新增管理端 Android 原生包发布接口 `POST /api/v1/manager/releases/android`，接收 `.apk` 与元数据（`version`、`versionCode`、`sha256`、`packageId`、可选 `notes`），严格拒绝未知或重复字段，流式校验大小与 SHA-256，强校验 `version` 唯一与 `versionCode` 严格递增（禁止覆盖与回退），不可覆盖落位 `xinmu-<version>.apk` 后原子替换公开 `latest.json`（仅含相对路径 `apkUrl` 且不含内部管理字段）。
- 新增管理端 Android 发布记录分页查询接口 `GET /api/v1/manager/releases/android`，沿用既有 `offset`/`limit` 分页规范，按 `id` 倒序返回包含发布者信息的历史记录。
- 新增 `AndroidRelease` 与 `WebsiteDeployment` 两张轻量持久化表记录发布历史、唯一性约束及发布者；历史官网版本目录默认保留不自动清理，便于手工回滚。
- 新增发布根目录与上传上限环境变量（`WEBSITE_DEPLOY_ROOT`、`ANDROID_RELEASE_ROOT`、`WEBSITE_ZIP_MAX_BYTES`、`ANDROID_APK_MAX_BYTES`）：未配置目录时允许服务正常启动，调用发布接口时明确返回 `500 INTERNAL_ERROR`；`.env.template` 与本机测试配置默认指向 `var/website`、`var/releases/android`（受 `.gitignore` 忽略）。
- 仓库内新增与生产同构的官网静态站点 Nginx 配置文件及本机 Docker Nginx + `frpc-desktop` 穿透 + 公网 Nginx 反代/APK 缓存运维说明；本机（测试内网机）落地时同步配置 `.env`、初始化 `var/` 发布目录并启动本机只读 Nginx 容器完成端到端验证。

## Capabilities

### New Capabilities

- `website-deployment`：管理端官网静态包 `.zip` 上传校验、安全解压、相对路径软链原子切换、部署审计持久化及目录权限保障。
- `android-release-publishing`：管理端 Android 归档 APK 流式校验、并发串行化发布、`version`/`versionCode` 唯一与严格递增约束、不可变 APK 落盘、公开 `latest.json` 原子更新及发布历史分页查询。

### Modified Capabilities

## Impact

- 服务端：在 `packages/health-service/src/health_service/` 新增发布领域相关模块（`models/releases.py`、迁移、`infrastructure/storage/releases.py`、`infrastructure/persistence/releases.py`、`application/releases.py`、`application/release_exceptions.py`、`schemas/{requests,responses,internal}/releases.py`、`api/v1/releases.py`），并在 `config/settings.py`、`config/urls.py`、`api/exceptions.py` 中装配；不新增第三方 Python 依赖，不改动普通渠道及推理链路。
- 数据：新增 `health_android_release` 与 `health_website_deployment` 两张表，外键关联 `health_user`（`on_delete=PROTECT`），通过数据库唯一与检查约束兜底数据合法性；并发发布通过 PostgreSQL 事务级咨询锁串行化。
- 配置与部署：更新 `.env.template`；新增 `deploy/nginx/website-static.conf`；在 `docs/development/` 补充本机 Docker `nginx:1.27-alpine`（`127.0.0.1:8080`）、`frpc-desktop` TCP 隧道及公网 Nginx 反代与 APK 缓存配置说明；更新 `docs/architecture/database-design.md`。
- 测试与验收：在 `tests/unit/` 与 `tests/integration/` 新增覆盖 zip 安全校验、APK 流式校验、并发版本冲突、原子切换、鉴权边界、未配置目录 `500` 及分页查询的测试，并在本机完成真实容器托管验证。
