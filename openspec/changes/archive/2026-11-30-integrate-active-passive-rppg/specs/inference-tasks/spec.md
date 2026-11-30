## MODIFIED Requirements

### Requirement: 最终提交可冻结类型化采集属性

最终提交 MUST 支持与 `clientMetadata` 并列的可选 `measurement` 对象；对象非空时 MUST 同时包含 `captureMethod`、`captureMode`、`durationMs`，不接受额外键。接触式 `fingertip/fingertip_chest` 仅允许 active 和严格正整数毫秒；面部 face 允许 active/passive 和非负整数毫秒，均不超过有符号 64 位上限。RPPG 提交 MUST 提供非空采集对象且来源匹配固定算法；旧算法保持属性缺失兼容。该对象 MUST 不接收检测时间、账号、渠道、模型或版本覆盖；产品检测时间继续使用服务端冻结的 `submittedAt`。

#### Scenario: 提交完整采集属性
- **WHEN** 用户向合法草稿提交方式为 fingertip_chest、来源为 active、实际时长为正整数的 measurement
- **THEN** 服务端按原提交检查接受任务，独立保存该对象和可选客户端元数据，不把它合并进资料快照

#### Scenario: 旧提交保持兼容
- **WHEN** 用户向既有非 RPPG 算法提交合法草稿时不传请求体、使用空对象、仅提供 clientMetadata，或令 measurement 为 null
- **THEN** 任务仍可提交，采集属性保存为缺失，不用默认主动来源、目标时长、输入文件或模型算法补造属性

#### Scenario: 采集对象不完整或类型非法
- **WHEN** 提交非对象采集属性、缺少任一必填键、空对象、未知方式、非法方式与来源组合，或时长为 null、布尔值、字符串、负数、小数、超出存储范围的整数，或接触式时长为零
- **THEN** 返回 HTTP 422 和 INVALID_INPUT，任务不转为已提交，不保存部分采集属性

#### Scenario: 不允许客户端覆盖检测时间和归属
- **WHEN** measurement 中提供 capturedAt、submittedAt、用户、渠道、模型、版本或其他未声明字段
- **THEN** 拒绝输入，不使用客户端字段覆盖服务端提交时间、任务归属或冻结版本

#### Scenario: 提交主动或无扰面部采集
- **WHEN** RPPG 草稿提交 face、与固定算法对应的 active 或 passive，以及合法实际 durationMs
- **THEN** 接受并冻结属性，durationMs=0 作为已报告零时长保留，不被当成缺失或替换为配置时长

#### Scenario: RPPG 缺少采集属性或来源不符
- **WHEN** RPPG 提交缺失或 null 的 measurement、非 face 方式，或来源与固定算法不一致；或者非 RPPG 算法提交 face/passive 属性
- **THEN** 返回 HTTP 422 和 INVALID_INPUT，任务仍为草稿，不保存部分快照

### Requirement: 本人任务详情只公开类型化采集属性

本人任务详情 MUST 提供可空 measurement：有属性时仅包含声明的 captureMethod、captureMode、durationMs，没有属性时为 null。面部任务 MUST 原样公开冻结的 face、active/passive 和非负实际时长，不能将零值转为空值。任务摘要与提交响应 MUST 保持既有摘要合同，不为此加载或公开私有元数据；任务完整结果、失败信息及文件授权合同 MUST 保持不变。

#### Scenario: 查询已冻结采集属性
- **WHEN** 用户读取本人当前渠道任务详情且该任务保存了采集属性
- **THEN** 详情返回原冻结 measurement 和既有 submittedAt，不返回 clientMetadata、完整资料快照或内部诊断

#### Scenario: 查询旧任务或草稿
- **WHEN** 查询未保存采集属性的旧任务或尚未提交的草稿
- **THEN** measurement 为 null，其他详情字段沿用原合同

#### Scenario: 列表与越权读取
- **WHEN** 用户查询任务列表，或访问其他账号／来源渠道的任务详情
- **THEN** 列表仍为原摘要，不增加采集对象；越权详情继续返回资源不存在，不泄露采集信息

#### Scenario: 读取无信号面部失败任务
- **WHEN** 本人合法面部任务以 NO_VALID_SIGNAL 结束且提交了 durationMs=0
- **THEN** 详情正常返回冻结采集属性和零时长、result=null 及合法质量拒绝，不因新增枚举或零值导致响应校验失败

## ADDED Requirements

### Requirement: RPPG 正常结束决定上传资格而不保证心率有效

RPPG 对接合同 MUST 要求登录后的主动及无扰正常完成会话上传四文件，不能按本地是否有心率筛掉正常会话。正常自动结束包括 target_duration 和 observation_timeout；提前停止或中断的 user_stop、page_left、app_background、interrupted MUST 不创建任务、不上传。后端执行读取会话后 MUST 拒绝不具备上传资格的结束原因，不将其解释为可入库的部分成功。

#### Scenario: 正常结束但没有有效心率仍上传
- **WHEN** 主动或无扰会话正常结束、四文件完整，但 signalStatus 为 no_valid_heart_rate 或 no_waveform
- **THEN** 客户端仍走既有任务创建、四文件上传及提交流程；服务端保留文件并以 NO_VALID_SIGNAL 失败，不生成心率健康记录

#### Scenario: 未就绪观察正常超时
- **WHEN** 会话收到过相机帧但未进入正式测量，以 observation_timeout 发布完整且自洽的空信号四文件
- **THEN** 允许上传并提交实际 durationMs=0，最终为无有效信号拒绝，不把观察耗时当作采集时长

#### Scenario: 提前停止或中断不触发网络写入
- **WHEN** 用户停止、离页、主动会话进入后台或无扰合法中断，即使本地存在完整产物和有效频谱窗口
- **THEN** 客户端不创建对应任务或上传其文件；错误调用已经进入服务端时，执行校验拒绝该会话，不保存成功心率

### Requirement: RPPG 实际时长来自正式测量边界

RPPG 的 durationMs MUST 由原生以同一单调时间轴上的正式测量开始及逻辑停止边界计算，未进入正式测量为 0。客户端 MUST 提交这个必填非空值并保证完成后恢复同步可读取；不得使用目标时长、会话墙钟差、脉搏跨度、观察时长或页面计时替代。后端 MUST 冻结提交值，不补造实际时长，也不改变 submittedAt 时间口径。

#### Scenario: 正常测量具有自己的实际耗时
- **WHEN** 主动或无扰使用各自配置目标完成采集，原生实际正式时长与目标或页面显示存在差别
- **THEN** 提交及详情保留原生实际整毫秒，不替换为 30 秒、12 秒等配置值，不计入找脸和文件收尾

#### Scenario: 进程恢复后同步同一轮
- **WHEN** 正常完成产物在页面离开、断网或应用恢复后才同步
- **THEN** 使用该轮已冻结实际时长和来源，不按恢复时刻重新计时，不因当前配置变化改写该轮时长

### Requirement: RPPG 复用既有任务及文件授权合同

RPPG MUST 通过当前渠道目录获得真实 modelId，使用既有创建、上传、提交、详情和文件下载接口。创建请求 MUST 保持仅接受 modelId，不引入服务端幂等保证；同逻辑名重传仍新增记录并保留历史，重复提交仍按状态冲突处理。四个原始输入在成功或失败后 MUST 继续按本人账号及来源渠道鉴权访问，不为成功复制输入文件或新增结果摘要。

#### Scenario: 读取全部原始产物
- **WHEN** 本人主动或无扰任务已成功或合法无信号失败，用户持有相应上传回执的 fileId
- **THEN** 可通过既有输入下载读取四份原文件，其他账号或其他来源渠道不能读取

#### Scenario: 已知任务恢复同步
- **WHEN** 客户端保存了该轮 taskId 和上传回执后恢复同步
- **THEN** 查询原任务，只有 DRAFT 才继续上传和提交，已提交或运行任务只查询，终态不重置或重新提交；账号和渠道不能被新登录身份重新归属

#### Scenario: 不宣称创建重试去重
- **WHEN** 客户端创建请求已成功但响应丢失，之后再次请求创建
- **THEN** 沿用既有创建语义，可能产生新任务；正式合同明确该风险，不以 sessionId、相近时间或前端串行宣称服务端幂等

### Requirement: RPPG 模型通过既有发布能力交付

系统 MUST 允许以 `rppg.active.offline.hr`、`rppg.passive.offline.hr` 创建各自 1.0.0 版本，绑定对应受控算法及 hr 指标，零制品发布。按本次授权，验证后配置到测试环境五个普通渠道 `android-cn/android-intl/ios-cn/ios-intl/wxapp`，不配置 manager、不修改其他模型选择。模型目录 MUST 返回真实版本、四个必需输入及 isExample=false；渠道目录开放不得被视为对应平台原生能力已交付。

#### Scenario: 目标渠道取得两个模型
- **WHEN** 经授权的测试环境发布配置完成后，五个普通渠道用户分别读取模型目录
- **THEN** 各渠道均可分别取得主动和无扰 RPPG 的真实 modelId、固定版本及四输入声明，不需要额外制品或专用上传端点

#### Scenario: 未配置渠道不可绕过目录
- **WHEN** 任一普通渠道尚未选择或已取消对应 RPPG 模型版本却尝试创建任务
- **THEN** 沿用现有无可用模型处理，不因本次算法注册自动开放该渠道或允许客户端指定版本
