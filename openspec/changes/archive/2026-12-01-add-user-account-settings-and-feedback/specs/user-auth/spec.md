# Spec Delta

## MODIFIED Requirements

### Requirement: 密码登录签发渠道绑定的双 Token
系统 MUST 在用户名和密码验证成功且账号可用时签发具有失效时间的 Access Token 和 Refresh Token；两者 MUST 同时绑定登录渠道和账号当前认证版本。登录失败 MUST 不透露用户名是否存在或账号是否停用。签发依据 MUST 与账号凭据修改保持一致，不得用已失效的旧密码签发新版本令牌。

#### Scenario: 分别从两个普通渠道登录
- **WHEN** 同一账号依次在 android-cn 和 wxapp 输入正确密码登录
- **THEN** 系统对同一账号签发各自绑定登录渠道、携带当前认证版本的 Access 和 Refresh，不创建两个账号或两份健康资料

#### Scenario: 无效凭证与停用账号
- **WHEN** 用户名不存在、密码错误，或账号已停用
- **THEN** 系统拒绝签发令牌，并向客户端返回相同的通用凭证错误文案

#### Scenario: 登录与改密并发
- **WHEN** 使用旧密码的登录与修改密码同时发生
- **THEN** 登录若先于改密完成，其令牌在改密提交后失效；若后于改密进行最终凭据校验，必须拒绝旧密码，不能用旧密码取得改密后的有效版本令牌

### Requirement: 受保护的本人账号访问
系统 MUST 只接受 Authorization Bearer 中有效且类型为 Access、渠道与请求路径一致、认证版本与当前账号一致的令牌访问普通渠道本人账号接口；账号停用时 MUST 拒绝现存 Access。本人 GET /users/me MUST 返回 userId、username 及可空 avatarUrl，头像地址 MUST 为当前渠道的受保护接口路径，不返回密码哈希或其他账号数据；注册响应 MUST 保持原有字段。

#### Scenario: 读取本人账号
- **WHEN** 有效 android-cn Access 调用该渠道的 GET /users/me
- **THEN** 返回令牌所属账号的 userId、username，及当前渠道头像读取地址或无头像时的 avatarUrl null，不返回密码或其他用户数据

#### Scenario: 无效令牌、错用类型与跨渠道访问
- **WHEN** 请求缺少 Access、携带过期 Access、以 Refresh 当作 Access，或以 android-cn Access 访问 wxapp 路径
- **THEN** 前三种请求被拒绝为未认证，渠道不匹配的请求被拒绝且不返回本人资料

#### Scenario: 凭据修改后的旧版本 Access
- **WHEN** 用户已修改密码或实际修改用户名，但之前的 Access 尚未到期
- **THEN** 本人账号查询返回 401 INVALID_TOKEN，不因旧令牌尚未到期而放行

#### Scenario: 注册公开字段不扩展
- **WHEN** 用户通过普通渠道成功注册账号
- **THEN** 注册成功载荷仍只包含既有 userId 和 username，不因本人查询新增 avatarUrl 而改变注册响应

### Requirement: Refresh 轮换和撤销
系统 MUST 仅在专用刷新接口接收有效 Refresh，并核对其渠道、账号可用状态和当前认证版本；刷新成功 MUST 同时返回绑定当前版本的新 Access 和 Refresh，并使旧 Refresh 不再可用，包括旧令牌的重复或并发使用。版本检查和消费旧令牌 MUST 与凭据修改保持一致，旧版本不得获得新版本凭证。

#### Scenario: Access 过期后刷新
- **WHEN** Access 已过期但 Refresh 有效且版本匹配，账号可用且刷新路径渠道匹配
- **THEN** 刷新无需有效 Access 即可成功，并返回该渠道当前版本的新 Access 和新 Refresh

#### Scenario: 旧 Refresh 重放或渠道不符
- **WHEN** 已轮换的 Refresh 再次被提交，或 Refresh 被提交到其他普通渠道的刷新路径
- **THEN** 系统拒绝签发新的令牌；同一旧 Refresh 的并发刷新至多成功一次

#### Scenario: 账号停用后的刷新
- **WHEN** 持有尚未到期 Refresh 的账号被停用
- **THEN** 系统拒绝刷新，不因已有令牌继续签发新的访问凭证

#### Scenario: 凭据修改与刷新并发
- **WHEN** 一个此前签发的 Refresh 与改密或实际改名并发使用
- **THEN** 轮换若先提交，其新令牌也在凭据修改提交后失效；若凭据修改先提交，刷新返回 401 INVALID_TOKEN，不能将旧版本升级成有效新版本

## ADDED Requirements

### Requirement: 本人校验当前密码后修改密码
系统 MUST 提供 POST /api/v1/{channel}/users/me/password，仅允许有效且渠道匹配的普通渠道 Access 提交 currentPassword 和 newPassword。系统 MUST 校验当前密码，对新密码应用现有密码强度规则并拒绝与旧密码相同的值，密码 MUST 仅以哈希保存。成功 MUST 返回 200、data null，不返回新令牌；失败不得改变密码或认证版本。

#### Scenario: 修改密码成功后重新登录
- **WHEN** 用户提交正确当前密码和有效新密码
- **THEN** 请求成功，客户端须清理登录态；旧密码不能登录，新密码可为同一 userId 重新登录

#### Scenario: 错误当前密码或无效新密码
- **WHEN** 当前密码错误，或新密码过弱、与当前密码相同，或包含未声明字段
- **THEN** 当前密码错误返回 401 INVALID_CREDENTIALS，其他输入错误返回 422 INVALID_INPUT；原密码和登录状态保持不变，不回显密码

### Requirement: 修改用户名并释放旧名称
系统 MUST 提供 PATCH /api/v1/{channel}/users/me/username，仅允许有效且渠道匹配的普通渠道 Access 提交 username 和 currentPassword。新用户名 MUST 沿用注册的规范化、字符验证和全局唯一规则，成功实际修改后旧用户名 MUST 立即释放，不保留占用或别名登录；userId、注册来源及已有业务数据归属 MUST 保持不变。

#### Scenario: 改名后使用新用户名重新登录
- **WHEN** 用户以正确当前密码将用户名修改为另一个有效未占用名称
- **THEN** 返回 200 及同一 userId 和规范化新用户名，不签发令牌；新用户名配合原密码可重新登录，旧用户名不能再登录原账号

#### Scenario: 旧用户名被其他账号注册
- **WHEN** 原账号改名成功后，另一用户使用已释放旧用户名注册
- **THEN** 新注册可成功且获得独立 userId、新资料和权限，不能访问原账号任务、测量、反馈或头像；原账号的旧令牌不会归属到新账号

#### Scenario: 重名或并发竞争
- **WHEN** 用户改名与另一注册或改名竞争同一个规范化用户名
- **THEN** 数据库唯一性保证至多一个账号占用目标名，失败修改返回 409 USERNAME_EXISTS，原用户名及认证版本保持不变，非用户名数据库故障不能误报重名

#### Scenario: 规范化后名称相同
- **WHEN** 用户提供正确当前密码，且目标用户名规范化后等于当前用户名
- **THEN** 返回当前 userId 和 username，不修改账号、审计时间或认证版本，不使现有登录失效

#### Scenario: 改名输入或当前密码错误
- **WHEN** 用户名不符合注册规则、请求带权限字段，或当前密码错误
- **THEN** 输入错误返回 422，当前密码错误返回 401 INVALID_CREDENTIALS，账号及全部业务数据保持不变

### Requirement: 凭据实际修改立即撤销全部旧登录
修改密码或实际修改用户名成功提交后，系统 MUST 拒绝该账号所有设备、所有渠道此前签发的 Access 和 Refresh，包括发起修改的当前登录及 manager 登录。撤销 MUST 与凭据保存原子生效，任何部分失败不得只修改其中一项。其他账号的登录 MUST 不受影响。普通登出仍 MUST 仅撤销提交的当前 Refresh，不扩大为全部登录撤销。

#### Scenario: 跨渠道和管理端旧凭证失效
- **WHEN** 同一账号持有 android-cn、wxapp 和 manager 的多组凭证，并从 android-cn 成功改密或实际改名
- **THEN** 提交后使用任何旧 Access 发起的新请求均返回 401，所有旧 Refresh 的刷新和登出均返回 401 INVALID_TOKEN；其他账号原有凭证保持有效

#### Scenario: 凭据保存失败
- **WHEN** 修改密码或用户名的保存操作回滚
- **THEN** 原凭据和认证版本保持原值，原有合法登录继续有效，不出现凭据已改而旧版本仍有效或反向撤销的部分结果

#### Scenario: 并发凭据修改
- **WHEN** 同账号用两个相同旧版本的有效 Access 同时提交实际凭据修改
- **THEN** 至多一个成功，另一个不能凭事务外已通过的鉴权继续修改，也不能恢复旧凭据或覆盖新版本

#### Scenario: 普通登出边界不变
- **WHEN** 用户仅调用既有 logout 撤销当前 Refresh，未修改凭据
- **THEN** 其他独立 Refresh 不受影响，此前 Access 仍按自身期限、账号状态和版本校验，不因为本次新增全局凭据撤销而一并失效

### Requirement: 认证版本声明强制且类型严格
新签发的 Access 和 Refresh MUST 含有非负整数 authVersion，并与当前账号版本一致。所有受保护业务访问和刷新 MUST 拒绝缺失、类型错误、负数或不匹配版本，不能将缺失版本当作默认有效值。manager 必须遵循相同版本规则，且保留现有渠道、可用状态、权限和令牌期限检查。

#### Scenario: 缺失或伪造版本值
- **WHEN** 一个签名及期限有效的令牌缺少 authVersion，或其值为布尔值、字符串、负数或旧版本
- **THEN** Access 访问和 Refresh 刷新均返回 401 INVALID_TOKEN，不静默兼容为有效版本

#### Scenario: 版本相同但管理权限撤销
- **WHEN** 用户认证版本未变，但 is_staff 已被撤销
- **THEN** 旧 manager Access 仍不能访问管理业务、旧 manager Refresh 不能刷新，版本匹配不替代当前管理权限检查

### Requirement: 当前密码验证尝试共享限流预算
修改密码和用户名的当前密码验证 MUST 共享按不可变用户 ID 隔离的跨设备、跨渠道尝试预算，默认每 300 秒最多 5 次，成功和失败均计入。系统 MUST 在执行密码验证前原子取得额度，超限返回 429 RATE_LIMITED，不修改账号。限制和窗口 MUST 可由正整数配置调整；限流服务不可用 MUST 返回安全服务错误，不静默放行。

#### Scenario: 跨接口跨渠道尝试
- **WHEN** 同账号通过 android-cn 改密码及 wxapp 改用户名累计消耗当前窗口全部额度，随后再发起一次尝试
- **THEN** 后续请求返回 429，不执行新的密码验证或凭据保存，切换渠道或接口不能绕过预算

#### Scenario: 并发及窗口恢复
- **WHEN** 剩余一个额度时同时提交两个请求，或在窗口到期后提交合法请求
- **THEN** 并发请求至多一个取得最后额度；窗口到期后可重新取得额度，其他账号预算不受影响

### Requirement: 凭据维护的外部安全边界
系统 MUST NOT 通过本次接口开放 manager 本人凭据修改、管理员代改其他用户、忘记密码找回或请求体指定用户。修改请求及错误响应 MUST 沿用既有 JSON 结构、稳定错误码和安全消息，日志 MUST NOT 包含密码、令牌或敏感正文。

#### Scenario: 越权和管理路径
- **WHEN** 请求试图通过 userId 指定他人、增加权限字段，或调用未开放的 manager 本人凭据修改路径
- **THEN** 额外字段按 422 拒绝，未开放路径按 404 拒绝，不改动任何账号或管理权限

#### Scenario: 敏感失败记录
- **WHEN** 密码校验或凭据保存发生已知输入错误或未知内部失败
- **THEN** 返回对应稳定错误和 requestId，不回显密码、令牌、SQL 或原始异常，日志仅保留安全元数据
