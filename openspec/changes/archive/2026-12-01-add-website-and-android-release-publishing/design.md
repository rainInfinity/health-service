# Design

## Context

`health-service` 采用 Django 5.2 + Django Ninja Extra（ASGI / Uvicorn）+ PostgreSQL 分层组织（`models`、`infrastructure`、`application`、`schemas`、`api/v1`），管理端入口统一由 `ChannelAccessAuth` 与 `require_manager_channel(request, "manager")` 保护，对外统一返回 `{ code, message, data, requestId }` 封套与北京时间字符串。动机与范围见 `proposal.md`，外部行为契约见 `specs/website-deployment/spec.md` 与 `specs/android-release-publishing/spec.md`。

部署与网络约束：
- 正式环境为同机部署：后端写入本机共享目录，同机 Nginx 直接提供静态托管与 APK 下载，不经 Django 转发大文件，不引入 CORS。
- 当前测试环境为内网机跑 `health-service`（本机无系统级 Nginx），通过 `frpc-desktop` 穿透至公网服务器的 `frps` + 公网 Nginx。本机支持 Docker，且 `127.0.0.1:8080` 端口空闲。

## Goals / Non-Goals

**Goals:**
- 在不新增第三方 Python 依赖的前提下，实现官网静态包部署、Android 归档 APK 发布与发布历史查询，沿用项目既有分层、鉴权、日志与异常处理约定。
- 保证发布过程的原子性与并发一致性：不覆盖已有 APK、不产生半成品文件或坏软链、严格维护 `versionCode` 单调递增及数据库记录与磁盘文件（`current`、`latest.json`）的一致性。
- 保持测试期与正式期同构：后端只写本地配置目录并统一使用相对路径软链与 `0755`/`0644` 权限，内网机通过轻量只读 Docker Nginx 容器托管，配合 `frpc-desktop` 与公网 Nginx 即可完成端到端测试。

**Non-Goals:**
- 不经 Django / Uvicorn 提供官网静态页面或 APK 文件下载；不配置 CORS。
- 不在后端引入跨机同步（SSH/SFTP/rsync）或对象存储适配。
- 不实现自动清理历史官网版本目录、自动回滚接口、Android 版本下架或管理后台 Web UI。
- 不修改现有普通渠道接口、推理任务链路或模型目录存储布局。

## Decisions

### 1. 环境变量的双层默认策略
- **决策**：`config/settings.py` 中新增 `_optional_configured_directory` 辅助逻辑：`WEBSITE_DEPLOY_ROOT` 与 `ANDROID_RELEASE_ROOT` 未设置或为空时解析为 `None`，**不阻塞 Django、测试或 `run_inference` 进程启动**；若显式设置了相对路径，沿用仓库语义相对 `PROJECT_ROOT` 解析。同时在 `.env.template`（及本机 `.env`）提供默认配置 `WEBSITE_DEPLOY_ROOT=var/website`、`ANDROID_RELEASE_ROOT=var/releases/android`（`var/` 已在 `.gitignore` 中忽略）。`WEBSITE_ZIP_MAX_BYTES`（默认 `20971520`）与 `ANDROID_APK_MAX_BYTES`（默认 `209715200`）沿用 `_positive_integer_env`，非法值在启动时报错。
- **权衡与备选**：备选方案是像 `AVATAR_ROOT` 一样在 `settings.py` 中默认指向 `var/...` 并在启动时强制创建。但规格明确要求“未配置对应目录或目录不可写时接口返回 `500 INTERNAL_ERROR`”，且 `run_inference` 与无发布需求的测试环境不应被迫初始化发布目录。采用双层默认同时满足规格要求与本地开箱即用。

### 2. 数据持久化与数据库约束
- **决策**：新增 `models/releases.py`（在 `models/__init__.py` 导出），继承 `AuditModel`：
  - `AndroidRelease`（表名 `health_android_release`）：
    - `version = CharField(max_length=32, unique=True)`
    - `version_code = PositiveIntegerField(unique=True)`（配合 `CheckConstraint(version_code__gt=0)`）
    - `package_id = PositiveBigIntegerField()`（配合 `CheckConstraint(package_id__gt=0)`）
    - `file_name = CharField(max_length=64, unique=True)`
    - `size_bytes = PositiveBigIntegerField()`（配合 `CheckConstraint(size_bytes__gt=0)`）
    - `sha256 = CharField(max_length=64)`（配合 `CheckConstraint(sha256__regex="^[0-9a-f]{64}$")`）
    - `notes = JSONField(default=list)`
    - `released_at = DateTimeField()`
    - `published_by = ForeignKey(settings.AUTH_USER_MODEL, on_delete=PROTECT, related_name="published_android_releases")`
  - `WebsiteDeployment`（表名 `health_website_deployment`）：
    - `release_dir = CharField(max_length=64, unique=True)`
    - `file_count = PositiveIntegerField()`（配合 `CheckConstraint(file_count__gt=0)`）
    - `deployed_at = DateTimeField()`
    - `published_by = ForeignKey(settings.AUTH_USER_MODEL, on_delete=PROTECT, related_name="website_deployments")`
- **权衡与备选**：`published_by` 关联用户外键而非仅存快照字符串，查询时通过 `select_related("published_by")` 返回当前 `userId` 与 `username`；`on_delete=PROTECT` 防止发布者账号被物理删除导致外键失效。

### 3. 并发控制与原子发布顺序
- **决策**：慢速磁盘 I/O（流式上传写 `.tmp/`、SHA-256 计算、zip 解压与安全校验）全部在数据库锁外完成；仅在最终提交阶段进入 `transaction.atomic(durable=True)` 并获取 PostgreSQL 事务级咨询锁（`SELECT pg_advisory_xact_lock(%s)`，官网部署与 Android 发布各自使用独立固定 64 位整数锁键）。
  - **Android 发布串行关键路径**：
    1. 锁外先校验表单字段与快速预检 `version`/`versionCode`（已冲突时直接返回 `409`，避免白写 200 MiB 临时文件）；随后流式写入 `${ANDROID_RELEASE_ROOT}/.tmp/<uuid>.apk.tmp`，边写边校大小上限并计算 `sha256`。
    2. 锁内重检 `version` 唯一性与 `version_code > current_max_version_code`；不满足则抛出冲突并清理临时文件，不触碰已有正式 APK。
    3. 锁内以 `os.link(tmp_path, final_apk_path)` + `os.unlink(tmp_path)` 落位 `xinmu-<version>.apk`（`os.link` 遇到同名目标会报 `FileExistsError`，从 OS 层保证绝不覆盖旧包），显式 `chmod(0o644)` 与 `fsync`。
    4. 锁内写入 `AndroidRelease` 记录。
    5. 锁内同目录写 `.latest-<uuid>.json.tmp`（UTF-8、`ensure_ascii=False`、`chmod(0o644)`、`fsync`）再 `os.replace` 替换 `latest.json`（仅含公开字段，`apkUrl` 为相对路径 `/releases/android/xinmu-<version>.apk`，`releasedAt` 使用 `format_beijing_datetime`）。
    6. 若步骤 3–5 任一步异常，回滚事务并清理本次新建的正式 APK 与临时文件（绝不删除历史上已发布的旧 APK 或覆盖旧 `latest.json`）。
  - **官网部署串行关键路径**：
    1. 锁外校验 `.zip` 大小、全量预检归档条目（防路径穿越、绝对路径、驱动器前缀、反斜杠、重复路径、符号链接及非普通文件；要求根 `index.html`；校验 15 种白名单后缀；累计解压总大小 `<= 100 MiB` 与文件数 `<= 2000`），解压至 `${WEBSITE_DEPLOY_ROOT}/releases/<YYYYMMDD-HHMMSS>-<6位hex>/`（时间戳使用北京时间），递归设权目录 `0o755`、文件 `0o644`。
    2. 锁内插入 `WebsiteDeployment` 记录，创建同目录临时软链 `.current-<uuid>.tmp` 指向相对路径 `releases/<release_dir>`，再 `os.replace` 原子替换 `${WEBSITE_DEPLOY_ROOT}/current`。失败则回滚事务并删除本次解压目录与临时软链。
- **权衡与备选**：仅依赖 `UNIQUE(version_code)` 无法阻止并发场景下 `versionCode=7` 先提交、`versionCode=6` 后提交破坏严格递增，也无法阻止 `latest.json` 被旧版本覆盖。表锁（`LOCK TABLE`）会阻塞 `GET` 读查询，而 `pg_advisory_xact_lock` 只串行化写发布且在空表场景同样有效，不影响并发读。

### 4. 存储隔离与 Nginx 权限模型
- **决策**：新增独立模块 `infrastructure/storage/releases.py`（不复用面向私有文件的 `LocalFileStorage` / `AvatarStorage`）。原因在于任务与头像文件采用 `0o600`/`0o700` 严格私有权限且通过 Django 鉴权下载，而发布目录面向同机或容器内只读 Nginx 托管，必须显式设置目录 `0o755`、文件 `0o644`（绕开进程 `umask` 影响），并且目录软链必须采用相对目标 `releases/<release_dir>` 以兼容 Docker 挂载路径映射。
- **目录检查**：每次写操作入口先确认配置路径非空，尝试 `mkdir(parents=True, exist_ok=True)` 并验证为真实目录且具备 `R_OK | W_OK | X_OK`；异常统一转为 `ReleaseStorageUnavailable` -> HTTP `500 INTERNAL_ERROR`，不向响应或日志泄露物理路径。

### 5. 严格 Multipart 解析与 OpenAPI 契约
- **决策**：参考 `api/v1/users.py` 的头像上传实现，两个 `POST` 上传接口在 `sync_to_async(..., thread_sensitive=True)` 内显式检查 `request.content_type == "multipart/form-data"` 并通过 Django `MultiPartParser` 解析，严格校验 `fields` 与 `files` 键集合及单值约束，在 `finally` 关闭全部临时上传文件句柄；同时在路由上配置 `openapi_extra` 声明准确的 multipart Schema。
- **权衡与备选**：Django Ninja 的 `Form(...)` / `File(...)` 参数绑定默认忽略未知额外字段，无法满足“任意未知字段返回 `422 INVALID_INPUT`”的规格要求。显式解析既符合项目既有头像上传模式，又能把同步 I/O 安全隔离在工作线程内。
- **字段校验**：`versionCode` 与 `packageId` 按正则 `^[1-9][0-9]*$` 解析（`versionCode` 额外限制 `<= 2_147_483_647` 以匹配 PostgreSQL `PositiveIntegerField` 及 Android 32 位上限）；`notes` 原文超过 `10000` 字符返回 `422`，合法时按行拆分、去首尾空白并丢弃空行。

### 6. 测试期 `frpc-desktop` + 本机 Docker Nginx 托管方案
- **决策**：在仓库中提供与生产同构的静态站点配置 `deploy/nginx/website-static.conf`（监听 `8080`，`root /srv/xinmu/website/current`，精确匹配 `/index.html` 与 `/releases/android/latest.json` 为 `Cache-Control: no-cache`，`/releases/android/` 为 `public, max-age=31536000, immutable`）。
- **本机与穿透衔接**：
  - 本机（测试内网机）使用固定镜像 `nginx:1.27-alpine` 启动容器 `health-service-website-nginx`，绑定 `127.0.0.1:8080:8080`，只读挂载 `var/website:/srv/xinmu/website:ro`、`var/releases/android:/srv/xinmu/releases/android:ro` 与 `deploy/nginx/website-static.conf:/etc/nginx/conf.d/default.conf:ro`。
  - `frpc-desktop` 新增一条 TCP 隧道（`127.0.0.1:8080` -> 公网 `127.0.0.1:18080`）。
  - 公网 Nginx 在 API 站点为 `^/api/v1/manager/(releases/android|website/deploy)$` 配置 `client_max_body_size 210m`、`proxy_read_timeout 300s`、`proxy_send_timeout 300s`、`proxy_request_buffering off`；在官网站点反代 `127.0.0.1:18080`，并可对 `/releases/android/` 开启 `proxy_cache` 缓解内网上行带宽瓶颈（同时保持 `/index.html` 与 `latest.json` 为 `proxy_cache off`）。

## Risks / Trade-offs

- **[数据库提交与磁盘写入无法真正两阶段原子]** 若 `os.replace` 替换 `latest.json`（或 `current`）成功后的瞬间 PostgreSQL `COMMIT` 发生极端崩溃，可能出现磁盘领先数据库一版 → 将替换动作放在事务内最后一步且紧邻提交，极大缩小窗口；若替换本身失败则完整回滚并清理新建文件，同时记录结构化错误日志供人工核对。
- **[Django ASGI 大文件上传双次落盘]** 默认 `TemporaryFileUploadHandler` 会先将超过 2.5 MiB 的上传写入系统临时目录，随后再流式复制到 `${ANDROID_RELEASE_ROOT}/.tmp/` 并算 SHA-256 → 发布属于低频管理操作，200 MiB 在本地 SSD 上双次顺序写耗时在秒级，可接受且避免占用大量内存；部署文档提醒确保系统临时目录与发布卷具备足够剩余空间。
- **[历史官网版本目录累积占磁盘]** 首期不自动删除 `${WEBSITE_DEPLOY_ROOT}/releases/` 下的历史目录 → 单次官网构建包上限 20 MiB、解压上限 100 MiB，短期内空间可控，并换取零成本手工回滚能力；运维文档说明手工清理旧目录的注意事项（禁止删除 `current` 所指目录）。
- **[ZIP 解压压缩比炸弹]** 虽仅限管理账号调用，但误传异常归档仍可能耗尽磁盘 → 通过流式读块校验解压累计字节数（`<= 100 MiB`）与文件数（`<= 2000`），超限立即中止并清理目标目录。

## Migration Plan

1. 应用新增数据库迁移，创建 `health_android_release` 与 `health_website_deployment` 两张表（纯新增，无存量数据变更或停机要求）。
2. 在部署环境 `.env` 中配置 `WEBSITE_DEPLOY_ROOT` 与 `ANDROID_RELEASE_ROOT`（本机测试环境使用 `var/website`、`var/releases/android`），创建对应目录并确认权限。
3. 启动或更新同机 Nginx（本机测试环境启动 `health-service-website-nginx` Docker 容器监听 `127.0.0.1:8080`，公网按文档补齐 `frpc-desktop` 隧道与公网 Nginx 配置）。
4. 重启 Web 服务，使用 `manager` 账号验证官网部署、Android 发布与历史查询，并通过 `http://127.0.0.1:8080` 验证静态页面、`latest.json` 与 APK 下载及响应头。
5. **回滚策略**：若需回退代码，保留新增表及已落盘的 `var/website`、`var/releases/android` 文件，不执行破坏性反向迁移；官网版本可直接调整 `current` 软链指向历史 `releases/<timestamp>-<shortId>` 目录。
