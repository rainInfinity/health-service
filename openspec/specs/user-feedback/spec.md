# user-feedback Specification

## Purpose

为普通渠道用户提供文字意见反馈及本人历史查询，使用户能够查看管理人员的一条官方回复，同时明确提交归属、跨渠道访问、管理权限和敏感内容保护，避免将反馈收集扩展为工单状态或聊天系统。

## Requirements

### Requirement: 已登录用户提交文字反馈
系统 MUST 允许五个普通渠道的已登录用户通过 `POST /api/v1/{channel}/feedbacks` 提交文字反馈。`category` MUST 为 `problem`、`suggestion` 或 `other`，`content` 去除首尾空白后 MUST 为 1～2000 字；可选 `contact` 最多 200 字、`appVersion` 最多 64 字。提交者和渠道 MUST 来自有效身份及路径，系统 MUST 拒绝客户端额外指定归属、回复、权限或时间字段。

#### Scenario: 成功提交反馈
- **WHEN** 有效 android-cn 用户提交合法类别、正文和可选联系方式
- **THEN** 返回 HTTP 201 及包含 `feedbackId`、正文、类别、联系方式、应用版本、提交渠道、`createdAt` 和 `reply: null` 的详情，提交者绑定当前用户

#### Scenario: 无效内容和归属伪造
- **WHEN** 请求包含空白正文、超长内容、无效类别、截图字段、`userId`、回复或自报提交时间
- **THEN** 返回 422 `INVALID_INPUT`，不新增反馈，也不回显提交内容

#### Scenario: 未填写可选信息
- **WHEN** 用户未提交可选字段或仅填写空白可选字符串
- **THEN** 对应字段保存并返回为 null，不将自报联系方式标记为已验证身份

### Requirement: 本人提交渠道的反馈历史和详情
系统 MUST 提供 `GET /api/v1/{channel}/feedbacks` 及 `GET /api/v1/{channel}/feedbacks/{feedbackId}`，只返回当前用户在该提交渠道的反馈。列表 MUST 使用 `offset`、`limit`，默认 0 和 20，限制 `offset >= 0`、`1 <= limit <= 100`，按提交时间和 ID 稳定倒序，返回 `items`、`total`、`offset`、`limit`；列表项及详情 MUST 包含可空 `reply`。

#### Scenario: 分页和空页
- **WHEN** 用户查询本人提交渠道历史，且多条反馈具有相同提交时间
- **THEN** 列表以 ID 倒序稳定排列，total 仅统计本人该渠道反馈；offset 超出最后一项时返回空 items，不制造错误或其他用户数据

#### Scenario: 他人或其他渠道的反馈
- **WHEN** 用户请求另一个账号的反馈，或使用本人有效 wxapp Access 请求本人 android-cn 反馈 ID
- **THEN** 返回统一 404 `NOT_FOUND`，不泄露正文、联系方式或回复

#### Scenario: 令牌渠道不匹配和无效分页
- **WHEN** android-cn Access 用于 wxapp 路径，或合法身份提交负 offset、零 limit 或超过 100 的 limit
- **THEN** 前者返回 403，后者返回 422，不返回反馈数据

### Requirement: 当前管理权限下的反馈查询
系统 MUST 提供 `GET /api/v1/manager/feedbacks` 和 `GET /api/v1/manager/feedbacks/{feedbackId}`。每次调用 MUST 验证有效 manager Access、账号可用及当前管理权限；管理分页 MUST 遵循普通分页边界，并允许按五个普通提交渠道中的一个 `channel` 过滤。管理详情 MUST 包含提交者 userId，不提供管理页面或新增管理账号注册。

#### Scenario: 管理人员跨用户查询
- **WHEN** 当前有管理权限的账号持有效 manager Access 按 android-cn 过滤反馈列表
- **THEN** 只返回该提交渠道的数据，包含必要提交者 ID，total 按相同过滤计算，并可读取相应详情

#### Scenario: 非管理身份和权限撤销
- **WHEN** 普通用户访问管理反馈，管理账号使用普通渠道 Access，或已失去管理权限的账号使用此前 manager Access
- **THEN** 按既有认证及权限契约拒绝，不返回任何用户反馈

#### Scenario: 非法来源过滤
- **WHEN** 管理查询将 channel 指定为 manager 或未知渠道
- **THEN** 返回 422 `INVALID_INPUT`，不将非法条件忽略为查询全部

### Requirement: 每条反馈只允许一次官方回复
系统 MUST 允许当前有管理权限的账号通过 `POST /api/v1/manager/feedbacks/{feedbackId}/reply` 为尚无回复的反馈提交一条官方回复，正文去除首尾空白后 MUST 为 1～2000 字。回复时间和操作人 MUST 由服务端确定；创建成功返回 201。已回复反馈 MUST 拒绝再次回复并返回 409 `CONFLICT`，并发请求 MUST 至多一条成功，不覆盖已提交回复。

#### Scenario: 创建官方回复
- **WHEN** 合法 manager 用户为无回复反馈提交有效 content
- **THEN** 返回唯一回复的 content 与 repliedAt；随后本人列表和详情的 reply 均能读到相同内容与时间

#### Scenario: 重复或并发回复
- **WHEN** 两个管理请求同时回复同一反馈，或已回复后再次发送相同或不同内容
- **THEN** 至多一个创建请求成功，其余返回 409，原已提交内容和回复时间保持不变

#### Scenario: 非法回复和资源缺失
- **WHEN** 回复正文为空白、超长或请求指定回复人／时间，或反馈不存在
- **THEN** 输入错误返回 422，资源缺失返回 404，均不产生部分回复

### Requirement: 无状态且不形成聊天的反馈展示
反馈 API MUST NOT 提供处理状态字段或状态流转；未回复时 `reply` MUST 为 null，已回复时 MUST 为单个包含 `content`、`repliedAt` 的对象而非列表。普通用户 MUST NOT 获得回复人员账号、权限等内部信息。系统 MUST NOT 开放反馈追问、回复编辑、回复删除或第二条回复的业务接口。

#### Scenario: 用户读取已回复反馈
- **WHEN** 本人读取一条已获官方回复的反馈
- **THEN** 得到一个 reply 对象，不出现待处理、已解决等状态，也不出现管理人员账号信息或聊天消息列表

#### Scenario: 试图修改或追加回复
- **WHEN** 普通用户或管理人员尝试通过未提供的方法编辑、删除官方回复或追加聊天消息
- **THEN** 按资源／方法边界返回 404 或 405，已有反馈及回复保持不变

### Requirement: 反馈数据和敏感内容保护
系统 MUST 持久保存反馈及合法回复，并保持提交者、提交渠道和回复字段的一致性，不允许出现只有回复时间或只有回复正文的部分状态。反馈、联系方式和回复 MUST NOT 写入请求或异常日志；失败响应 MUST 沿用安全错误契约，所有业务日期时间 MUST 沿用北京时间秒级字符串格式。

#### Scenario: 回复保存失败
- **WHEN** 保存回复的数据库操作失败
- **THEN** 原反馈仍保持无回复，不能返回成功，也不能留下部分可见回复字段

#### Scenario: 日志与响应不泄露正文
- **WHEN** 包含反馈、联系方式或回复内容的成功或失败请求被记录
- **THEN** 日志仅保留安全请求元数据，响应和日志不包含 SQL、物理路径、底层异常或敏感请求原文；合法详情中的业务正文仍按权限正常返回
