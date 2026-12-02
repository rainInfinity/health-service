# website-deployment Specification

## Purpose

提供受管理渠道保护的官网静态构建包上传、内容安全校验、原子目录切换与部署审计能力，使运维或自动化脚本能够通过同机静态服务器无中断发布官网，且不经应用进程转发静态资源。

## Requirements

### Requirement: 官网部署接口的管理渠道鉴权
`POST /api/v1/manager/website/deploy` MUST 仅接受有效的 `manager` 渠道 Access Token，并逐请求核验当前账号可用且具备管理权限；未认证、普通渠道令牌或权限已撤销的账号 MUST 被拒绝且不得写入任何文件。

#### Scenario: 缺失或失效令牌被拒绝
- **WHEN** 请求未携带有效 `Authorization: Bearer` 令牌或令牌已过期／因凭据变更失效
- **THEN** 接口返回 HTTP 401、`code: "INVALID_TOKEN"` 和统一 JSON 错误结构，不触碰部署目录

#### Scenario: 非管理渠道或非管理员被拒绝
- **WHEN** 请求携带普通渠道有效令牌，或令牌所属账号当前不具备管理权限或已停用
- **THEN** 接口返回 HTTP 403、`code: "CHANNEL_FORBIDDEN"` 和统一 JSON 错误结构，不触碰部署目录

### Requirement: 官网部署请求格式与上传限制校验
`POST /api/v1/manager/website/deploy` MUST 仅接受 `multipart/form-data` 中的单个必填 `file` 字段，拒绝任何未知或重复表单／文件字段；上传文件 MUST 为非空 `.zip` 且字节数不超过 `WEBSITE_ZIP_MAX_BYTES`（默认 `20971520`）。

#### Scenario: 包含未知或重复字段
- **WHEN** 请求不是 `multipart/form-data`、缺少 `file`、提交多个 `file` 或附带任意额外表单字段
- **THEN** 接口返回 HTTP 422、`code: "INVALID_INPUT"`，不创建版本目录或切换软链

#### Scenario: 非法后缀、空文件或超过大小上限
- **WHEN** 上传文件名后缀不是 `.zip`（大小写不敏感）、文件内容为空、不是合法 zip 压缩包或大小超过 `WEBSITE_ZIP_MAX_BYTES`
- **THEN** 接口返回 HTTP 422、`code: "INVALID_INPUT"`，且不残留临时或目标目录

### Requirement: 官网压缩包内容安全与白名单校验
系统 MUST 在解压落盘前校验整个 `.zip` 归档：必须包含根目录 `index.html`，拒绝绝对路径、Windows 驱动器前缀、反斜杠、`..` 路径穿越、重复路径、符号链接及非普通文件，仅放行白名单静态后缀（大小写不敏感：`.html`、`.css`、`.js`、`.svg`、`.png`、`.jpg`、`.jpeg`、`.webp`、`.ico`、`.json`、`.txt`、`.woff`、`.woff2`、`.webmanifest`、`.xml`），并强制解压总字节数不超过 `104857600`（100 MiB）且有效文件数不超过 `2000`。

#### Scenario: 缺少根目录 index.html
- **WHEN** 上传的 `.zip` 仅在子目录包含 `index.html` 或完全不包含 `index.html`
- **THEN** 接口返回 HTTP 422、`code: "INVALID_INPUT"`，不改变当前线上版本

#### Scenario: 包含路径穿越、符号链接或非法后缀
- **WHEN** 上传的 `.zip` 包含 `../escape.html`、`/etc/passwd`、符号链接条目或 `.php`/`.sh` 等非白名单后缀文件
- **THEN** 接口返回 HTTP 422、`code: "INVALID_INPUT"`，不写入部署目录且不改变 `current`

#### Scenario: 触发解压总大小或文件数防线
- **WHEN** 上传的 `.zip` 解压后总字节数超过 100 MiB 或有效普通文件数量超过 2000
- **THEN** 接口返回 HTTP 422、`code: "INVALID_INPUT"`，并清理已产生的临时内容

### Requirement: 官网版本目录原子切换、权限保障与审计记录
校验通过后，系统 MUST 将静态文件解压到 `${WEBSITE_DEPLOY_ROOT}/releases/<timestamp>-<shortId>/`，确保新建目录权限为可遍历可读、静态文件权限对同机静态服务器可读，通过相对路径临时软链原子替换 `${WEBSITE_DEPLOY_ROOT}/current`，并持久化部署审计记录（含版本目录名、有效文件数、部署时间与当前发布者）；历史版本目录 MUST 保留不自动清理，成功返回 HTTP 201、统一 JSON 封套及北京时间 `deployedAt`。

#### Scenario: 首次与重复部署均原子生效
- **WHEN** 管理员连续两次上传合法的官网 `.zip` 构建包
- **THEN** 两次请求均返回 HTTP 201 及包含 `deploymentId`、`fileCount`、`deployedAt`（北京时间）和 `publishedBy`（`userId`、`username`）的响应；`current` 相对软链原子指向最新 `releases/<timestamp>-<shortId>`，前一次版本目录保留完整

#### Scenario: 并发部署保持目录与审计顺序一致
- **WHEN** 两个合法官网部署请求并发到达
- **THEN** 系统串行化最终软链切换与审计落库，最终 `current` 指向的目录与最新一条部署审计记录一致，不出现软链损坏或半成品目录

### Requirement: 官网部署根目录配置与不可用保护
服务启动时 `WEBSITE_DEPLOY_ROOT` MUST 允许未配置，不影响非发布功能与推理进程启动；相对路径配置 MUST 相对于仓库根目录解析。当 `WEBSITE_DEPLOY_ROOT` 未配置、不存在不可创建或当前进程无读写权限时，部署接口 MUST 返回 HTTP 500、`code: "INTERNAL_ERROR"` 且不写入半成品。

#### Scenario: 未配置部署根目录时请求失败
- **WHEN** 进程环境与 `.env` 均未配置 `WEBSITE_DEPLOY_ROOT` 时调用官网部署接口
- **THEN** 服务可正常启动，但该接口返回 HTTP 500、`code: "INTERNAL_ERROR"`，且不泄露服务器路径或异常细节

#### Scenario: 目录不可写时请求失败
- **WHEN** `WEBSITE_DEPLOY_ROOT` 指向不可写位置或非目录路径时调用官网部署接口
- **THEN** 接口返回 HTTP 500、`code: "INTERNAL_ERROR"`，且不污染线上目录
