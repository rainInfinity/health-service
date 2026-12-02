# android-release-publishing Specification

## Purpose

提供受管理渠道保护的 Android 原生归档 APK 发布、完整性校验、版本单调递增控制、公开 `latest.json` 原子更新及发布历史分页查询能力，确保官网静态分发与 Pushy 原生基准保持一致且支持 HTTP/IP 与 HTTPS/域名无代码切换。

## Requirements

### Requirement: Android 发布与历史接口的管理渠道鉴权
`POST /api/v1/manager/releases/android` 与 `GET /api/v1/manager/releases/android` MUST 仅接受有效的 `manager` 渠道 Access Token，并逐请求核验当前账号可用且具备管理权限；未认证、普通渠道令牌或无管理权限的请求 MUST 被拒绝。

#### Scenario: 未认证或无效令牌被拒绝
- **WHEN** 请求未提供有效 Bearer 令牌或令牌已过期／撤销
- **THEN** 发布与查询接口均返回 HTTP 401、`code: "INVALID_TOKEN"` 和统一 JSON 错误结构

#### Scenario: 非管理渠道或权限不足被拒绝
- **WHEN** 请求使用普通渠道有效令牌或已撤销管理权限的账号令牌
- **THEN** 发布与查询接口均返回 HTTP 403、`code: "CHANNEL_FORBIDDEN"` 和统一 JSON 错误结构

### Requirement: Android 发布请求字段与格式严格校验
`POST /api/v1/manager/releases/android` MUST 仅接受 `multipart/form-data`，包含必填 `file`（`.apk` 后缀）、`version`（`[0-9A-Za-z._-]`，长度 1–32）、`versionCode`（无前导零正整数，满足 `^[1-9][0-9]*$` 且在 32 位正整数范围内）、`sha256`（64 位小写十六进制）、`packageId`（无前导零正整数，满足 `^[1-9][0-9]*$`）及可选 `notes`（原文不超过 10000 字符，按行拆分、去首尾空白并忽略空行，缺省为空数组）；任何未知字段、重复字段或格式非法输入 MUST 返回 HTTP 422、`code: "INVALID_INPUT"`。

#### Scenario: 未知字段、重复字段或缺失必填项
- **WHEN** 请求附带未声明的表单／文件字段、重复提交同一字段或缺失任意必填项
- **THEN** 接口返回 HTTP 422、`code: "INVALID_INPUT"`，不写入任何临时或正式文件

#### Scenario: 字段格式或 notes 规范化边界
- **WHEN** `version` 含非法字符、`versionCode` 或 `packageId` 为 `0`/负数/含前导零或空白、`sha256` 非 64 位小写十六进制、文件非 `.apk` 后缀，或 `notes` 原文超过 10000 字符
- **THEN** 接口返回 HTTP 422、`code: "INVALID_INPUT"`；当 `notes` 为含空行和首尾空格的多行文本时，持久化与返回结果仅保留去除首尾空白后的非空行数组

### Requirement: APK 流式落盘、大小上限与 SHA-256 核对
服务端 MUST 将上传的 APK 流式写入 `${ANDROID_RELEASE_ROOT}/.tmp/` 临时文件并同步计算真实 `sizeBytes` 与 `sha256`；当文件为空、大小超过 `ANDROID_APK_MAX_BYTES`（默认 `209715200`）或实算 `sha256` 与请求参数不一致时，系统 MUST 立即删除临时文件并返回 HTTP 422、`code: "INVALID_INPUT"`。

#### Scenario: 上传 APK 与声明 SHA-256 不一致
- **WHEN** 客户端上传合法 `.apk` 文件但表单中的 `sha256` 与服务端实算摘要不匹配
- **THEN** 系统删除 `.tmp/` 中的临时文件并返回 HTTP 422、`code: "INVALID_INPUT"`，不创建数据库记录也不更新 `latest.json`

#### Scenario: 空文件或超过大小上限
- **WHEN** 上传的 APK 为 0 字节或字节数超过 `ANDROID_APK_MAX_BYTES`
- **THEN** 系统删除临时文件并返回 HTTP 422、`code: "INVALID_INPUT"`

### Requirement: 版本唯一性、严格递增与并发串行化发布
`version` MUST 全局唯一，`versionCode` MUST 全局唯一且严格大于当前已发布的最大 `versionCode`，禁止覆盖同版本或回退版本；违反时 MUST 返回 HTTP 409、`code: "CONFLICT"` 且不得覆写或删除已存在的正式 APK 文件。多个并发发布请求 MUST 串行化提交，保证数据库最大 `versionCode` 与磁盘 `latest.json` 始终对应同一最新版本。

#### Scenario: 重复版本或非严格递增的 versionCode
- **WHEN** 已发布 `version="1.0.5"`、`versionCode=6`，管理员再次上传 `version="1.0.5"`（任意 `versionCode`）或 `version="1.0.6"` 且 `versionCode <= 6`
- **THEN** 接口返回 HTTP 409、`code: "CONFLICT"`，已有 `xinmu-1.0.5.apk`、`latest.json` 与数据库记录保持原样

#### Scenario: 并发上传不同版本保持最终一致
- **WHEN** 两个合法请求分别以 `versionCode=6` 和 `versionCode=7` 并发提交
- **THEN** 若 `versionCode=7` 先完成提交，则 `versionCode=6` 在串行检查中收到 HTTP 409、`code: "CONFLICT"` 且临时文件被清理；若 `versionCode=6` 先完成提交，则两者依次成功且 `latest.json` 最终指向 `versionCode=7`

### Requirement: 不可变 APK 落盘、公开 latest.json 原子更新与发布响应
发布成功后，系统 MUST 将 APK 不可覆盖地落位至 `${ANDROID_RELEASE_ROOT}/xinmu-<version>.apk` 并确保同机静态服务器可读，持久化发布记录，并通过同目录临时文件原子替换 `${ANDROID_RELEASE_ROOT}/latest.json`。`latest.json` MUST 使用相对路径 `apkUrl`（`/releases/android/xinmu-<version>.apk`）、北京时间 `releasedAt` 且不得包含 `publishedBy` 等内部管理字段；HTTP 201 响应 MUST 返回统一 JSON 封套与包含 `releaseId` 和 `publishedBy` 的完整发布对象。

#### Scenario: 发布成功生成不可变 APK 与公开 latest.json
- **WHEN** 管理员首次提交合法的 `version="1.0.5"`、`versionCode=6`、`packageId=12345` 与匹配的 APK
- **THEN** 接口返回 HTTP 201，响应 `data` 包含 `releaseId`、`version`、`versionCode`、`sizeBytes`、`sha256`、`packageId`、`apkUrl`（`"/releases/android/xinmu-1.0.5.apk"`）、北京时间 `releasedAt`、`notes` 及 `publishedBy`；磁盘同时存在可读的 `xinmu-1.0.5.apk` 与不含 `publishedBy` 的 `latest.json`

#### Scenario: 落盘或写 latest.json 失败时回滚一致性
- **WHEN** 正式落位后写入数据库或原子更新 `latest.json` 发生异常
- **THEN** 系统回滚本次数据库事务并清理本次新建文件，不覆盖已有正式 APK 与旧版 `latest.json`，返回 HTTP 500、`code: "INTERNAL_ERROR"`

### Requirement: Android 发布记录管理端分页查询
`GET /api/v1/manager/releases/android` MUST 支持 `offset`（默认 `0`，`>= 0`）与 `limit`（默认 `20`，`1–100`）查询参数，拒绝未知查询参数与越界分页（返回 HTTP 422、`code: "INVALID_INPUT"`），按 `id` 倒序返回统一分页对象 `{ items, total, offset, limit }`，其中每条记录结构与发布成功响应的 `data` 一致。

#### Scenario: 正常倒序分页查询
- **WHEN** 已发布多条 Android 记录，管理员请求 `GET /api/v1/manager/releases/android?offset=0&limit=20`
- **THEN** 接口返回 HTTP 200 及 `{ items, total, offset, limit }`，`items` 按 `releaseId` 倒序排列，每条记录包含北京时间 `releasedAt`、相对路径 `apkUrl` 与 `publishedBy`

#### Scenario: 非法分页参数或未知查询参数
- **WHEN** 请求携带 `offset=-1`、`limit=0`、`limit=101` 或未知查询参数
- **THEN** 接口返回 HTTP 422、`code: "INVALID_INPUT"`

### Requirement: Android 发布根目录配置与不可用保护
服务启动时 `ANDROID_RELEASE_ROOT` MUST 允许未配置，不影响非发布功能与推理进程启动；相对路径配置 MUST 相对于仓库根目录解析。当 `ANDROID_RELEASE_ROOT` 未配置、不存在不可创建或当前进程无读写权限时，发布接口 MUST 返回 HTTP 500、`code: "INTERNAL_ERROR"` 且不写入半成品；历史查询接口不依赖磁盘目录写入，在未配置目录时仍可正常查询数据库记录。

#### Scenario: 未配置发布根目录时上传失败但查询可用
- **WHEN** 进程环境与 `.env` 均未配置 `ANDROID_RELEASE_ROOT`
- **THEN** 服务可正常启动，`POST /api/v1/manager/releases/android` 返回 HTTP 500、`code: "INTERNAL_ERROR"`，`GET /api/v1/manager/releases/android` 仍可正常返回 HTTP 200 分页结果
