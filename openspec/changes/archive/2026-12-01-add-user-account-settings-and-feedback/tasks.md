# Tasks

按依赖落地实现、对应测试和文档；任务中的测试名称用于界定完成判据，不要求编辑途中反复运行。所有代码修改完成后统一运行覆盖变更及直接调用方的定向验证，不运行整套推理测试或全量算法基准。

## 1. 数据模型与迁移

- [x] 1.1 在账号模型增加非负 `auth_version`（默认 0）及可空 `avatar_storage_key`，生成迁移并补充 `tests/integration/models/test_accounts.py`；以历史账号保留原 userId、用户名、密码哈希和注册来源，且无头像、版本为 0 的迁移结果验证完成。
- [x] 1.2 新增反馈模型、导出和迁移，包含提交用户／渠道、类别、正文、可选联系及应用版本、可空单次回复字段、审计时间和必要索引；新增 `tests/integration/models/test_feedbacks.py`，以非法类别、部分回复字段被数据库约束拒绝和合法反馈可持久化验证完成。
- [x] 1.3 更新 `docs/architecture/database-design.md` 中账号及反馈表定义，明确用户名不保留历史占用、头像不属于健康资料、反馈没有处理状态；以文档字段及约束与本组迁移一致验证完成。

## 2. 认证版本与凭据修改

- [x] 2.1 在修改令牌签发、鉴权和账号应用用例前使用 LSP references 定位直接调用方；使新 Access／Refresh 携带严格非负整数 `authVersion`，访问、刷新和登出均检查当前版本，补充或更新 `tests/integration/api/test_user_accounts.py`、`tests/integration/api/test_token_lifetimes.py` 和 `tests/unit/test_manager_authorization.py` 中相关场景；以缺失／非法／旧版本被拒绝、普通与管理有效令牌仍通过、有效期及独立登出行为不变验证完成。
- [x] 2.2 将登录最终密码及用户名校验和令牌签发置于用户行锁保护的事务内，保持 Refresh 既有锁顺序，在锁内重检版本、可用状态和管理权限；在 `tests/integration/users/test_accounts.py` 补充确定性的并发场景，以旧密码不能获取改密后有效版本、旧 Refresh 不能升级版本验证完成。
- [x] 2.3 在 `.env.template` 及 settings 增加正整数 `ACCOUNT_CHANGE_ATTEMPT_LIMIT=5`、`ACCOUNT_CHANGE_ATTEMPT_WINDOW_SECONDS=300`，通过现有 Redis 实现按用户 ID、两种修改共享的原子尝试预算；新增 `tests/unit/test_account_change_limits.py` 及必要隔离 Redis 集成场景，以跨渠道预算、并发最后额度、窗口恢复、其他用户隔离及 Redis 故障不放行验证完成。
- [x] 2.4 实现本人修改密码请求 schema、应用用例和路由，锁内复核请求认证版本及当前密码，沿用密码验证器，原子保存哈希和递增版本，返回统一 200/data null；新增 `tests/integration/api/test_account_credentials.py`，以弱密码／相同密码／错误当前密码失败不改状态，成功后所有渠道旧凭证失效且新密码可登录验证完成。
- [x] 2.5 实现本人修改用户名请求 schema、应用用例和路由，复用注册规范化及唯一约束，只转换明确用户名冲突，实际修改时原子递增版本；扩展本组账号 API 和 users 测试，以旧名释放、同名请求不变更、与注册竞争、业务外键不变、非用户名故障不误报以及并发旧版本修改至多一个成功验证完成。
- [x] 2.6 同步迁移受影响的令牌测试构造与真实输出断言，不用跳过版本检查或放宽断言保留旧契约；覆盖本人资料、任务查询和管理目录等直接认证调用方，以本组定向运行时真实签发新格式令牌、旧 Access 无法访问这些接口验证完成。
- [x] 2.7 更新 `docs/frontend-integration.md` 的改密／改名请求、错误码、成功后重新登录、旧用户名复用风险及普通登出区别，更新 `docs/development/environment.md` 的限流配置和新旧认证进程不可混跑约束；以文档示例使用正确接口、无自动签发新令牌或兼容缺失版本的错误承诺验证完成。

## 3. 私有头像管理

- [x] 3.1 使用 `uv` 为 health-service 包新增 Pillow 并更新 `uv.lock`；新增 `AVATAR_ROOT=var/avatars`、`AVATAR_MAX_UPLOAD_BYTES=5242880`、`AVATAR_MAX_PIXELS=16000000` 配置及 `.env.template` 说明，扩展 `tests/unit/test_settings_environment.py`；以依赖锁定、相对路径解析和非法空／零／负数配置明确失败验证完成。
- [x] 3.2 新增头像图片处理职责，限制真实格式、上传字节、像素及单帧，完整解码、EXIF 转正、去元数据、透明背景合成并输出最长边 512 的 RGB JPEG；新增 `tests/unit/test_avatar_images.py`，以实际解码输出的方向／比例／尺寸及无 EXIF、伪造格式／动画／损坏和上限边界拒绝验证完成。
- [x] 3.3 新增受保护头像存储，按用户 ID 和服务端 UUID 生成相对键，复用最小必要存储安全逻辑，不改任务及制品布局；新增 `tests/unit/test_avatar_storage.py`，以带路径原文件名、符号链接／目录穿越、唯一写入及受控清理不能访问根目录外文件验证完成。
- [x] 3.4 实现头像应用用例、锁内账号及版本复核、提交前新文件准备与失败回收、提交后旧文件清理和幂等删除；新增 `tests/integration/users/test_avatars.py`，以数据库失败保留旧图、两次上传／上传删除并发不误删有效图、提交后清理失败仍保留新引用验证完成。
- [x] 3.5 在本人路由提供 multipart PUT、文件 GET 和 DELETE，为 GET /users/me 分离本人响应 schema 并增加可空 `avatarUrl`；新增 `tests/integration/api/test_user_avatars.py`，更新 `tests/integration/api/test_user_accounts.py` 的本人输出断言；以跨普通渠道读同一图、无认证拒绝、无图 404、图片响应头正确、注册原字段不变及 multipart 额外用户字段拒绝验证完成。
- [x] 3.6 更新 `docs/frontend-integration.md` 的头像上传、Bearer 二进制读取、退出后清除客户端图片资源和默认头像展示，更新 `docs/development/environment.md` 中独立非公开目录、共享存储、孤儿文件及配置说明；以示例不把令牌放 URL、不把头像根目录设为静态目录验证完成。

## 4. 文字反馈与单条官方回复

- [x] 4.1 新增反馈请求、响应及内部已求值数据结构和 persistence/application 用例，完成正文及可选字段规范化、按用户与提交渠道分页和详情过滤；新增 `tests/integration/users/test_feedbacks.py`，以分页稳定倒序、空页、边界输入、其他用户／渠道不可见和读取不触发额外懒查询验证完成。
- [x] 4.2 新增普通渠道反馈提交、列表、详情路由并在 `config/urls.py` 注册，成功及失败使用既有响应包装；新增 `tests/integration/api/test_user_feedbacks.py`，以 201 创建、reply null、字段／归属伪造拒绝、跨账号 404、错渠道 403 及北京时间字段验证完成。
- [x] 4.3 新增 manager 反馈列表、详情及 channel 来源过滤，复用逐请求当前管理权限校验；新增 `tests/integration/api/test_manager_feedbacks.py`，以有效 manager 可跨用户查询、普通令牌／普通账号／已撤权 manager 被拒、非法来源过滤 422 验证完成。
- [x] 4.4 实现反馈行锁保护的一次性官方回复，服务端确定回复人和时间，已回复返回 409，不开放编辑、删除或追问；扩展本组 users 和管理 API 测试，以并发至多一个成功、重发不覆盖、事务失败无部分回复、本人随后读取单个 reply 对象且无处理状态及管理账号信息验证完成。
- [x] 4.5 更新 `docs/frontend-integration.md` 中用户反馈、本人历史与详情及管理回复接口章节；以请求字段、提交渠道隔离、单条不可追加回复、无状态、无回复时 null、分页和错误示例与本组 API 一致验证完成。

## 5. 跨功能安全与最终验收

- [x] 5.1 在 `tests/integration/workflows/test_account_settings.py` 增加隔离用户的短流程：上传头像、提交反馈、管理回复、读取回复、改名、旧用户名重新注册、重新登录后核对原用户数据归属；以不可变 userId 保留原头像／反馈／健康数据、新旧账号互不可见，以及原管理和普通旧令牌均失效验证完成。
- [x] 5.2 扩展 `tests/integration/api/test_request_logging.py` 中与新接口直接相关的场景，覆盖反馈、回复、头像和密码错误；以真实日志不含敏感正文、联系方式、图片或凭据，失败响应只有安全码与请求标识，官方回复普通投影不暴露管理身份验证完成。
- [x] 5.3 在最后一次代码与断言修改后运行本次新增及直接受影响测试文件，包含账号模型／users／API、令牌期限、管理鉴权、本人资料、必要任务与目录鉴权调用方，以及头像和反馈文件；以定向 pytest 全部通过验证，不运行全部测试目录或算法基准，实际运行文件清单和结果须随实施交付。
- [x] 5.4 使用隔离数据库、Redis 命名空间和临时头像目录启动真实 ASGI 服务，通过 HTTP 完成反馈提交—管理回复—本人读取、头像上传—读取—删除、改密／改名—旧 Access 和 Refresh 拒绝—新凭据登录；以实际状态码、JSON 和图片字节及响应头验证完成，不改变 `test-user-01` 的用户名或密码，清理本次专用临时文件及进程。
