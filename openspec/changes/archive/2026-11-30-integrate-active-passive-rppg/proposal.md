# Proposal

## Why

Android 已能为主动面部与无扰 RPPG 生成完整四文件，但 health-service 尚不能接收对应输入、汇总心率或将结果纳入健康查询。需要复用现有模型与任务链路接入手机已计算的结果，而不是在服务端重跑信号算法。

## What Changes

- 注册 `rppg.active.offline.hr.v1`、`rppg.passive.offline.hr.v1`，共用四文件校验及频谱窗口均值实现；必需输入为 `session`、`pulse`、`hr`、`beat`，无制品、无必需健康资料、拒绝非空参数。
- 完整保存 `session.json`、`pulse.csv`、`hr.csv`、`beat.csv`；校验当前 `rppg-session-v2` 的结构、身份、来源、计数、片段及时间关系。仅从唯一有效频谱窗口汇总未舍入心率，不使用逐搏均值、不重新评分或执行频谱分析。
- 正常完成的主动及无扰会话均进入上传流程，包括没有有效心率的会话；提前停止或中断的会话不创建任务、不上传。合法无有效窗口复用 `NO_VALID_SIGNAL` 质量拒绝，保留输入，不产生健康记录。
- 扩展采集属性为 `face + active/passive`；`durationMs` 必填非空，表示实际正式采集时长，允许为 0。原接触式采集仍仅允许主动来源和严格正时长，旧任务缺失属性仍保持 null。
- 让现有 `heartRate` 查询支持两个 RPPG 来源，准确返回实际算法身份及 `captureMethod/captureMode/durationMs`；RPPG 的 `quality` 为 null。沿用 `submittedAt` 归档，不另建 RPPG 查询、记录表或产品指标。
- 定义无制品模型 `rppg.active.offline.hr`、`rppg.passive.offline.hr` 的首版 `1.0.0` 发布与联调步骤；经用户授权，在验证后发布到测试环境全部五个普通渠道，不改其他模型选择，不宣称其他平台具备原生采集能力。
- 明确跨端时长与恢复同步合同：前端须从原生取得实际时长、按来源映射四文件、冻结账号及渠道归属，并持久保存已知任务和上传回执。创建请求保持仅含 `modelId`，本次明确不实现创建幂等、文件去重或重复提交成功重放，保留创建回执丢失可能重复建任务的风险。

## Capabilities

### New Capabilities

无。复用项目已有的算法、任务、持久化和健康查询能力边界。

### Modified Capabilities

- `inference-algorithms`：新增双来源 RPPG 四文件解析、输入一致性、有效窗口汇总及独立结果合同；区分手机结果汇总与服务端信号推理阶段。
- `inference-tasks`：扩展面部采集属性与非负实际时长，定义正常完成上传资格、任务固定来源与输入来源一致性；保留既有创建及文件上传语义。
- `health-data-model`：扩展采集属性成组约束，支持面部主动／无扰及零时长，不改变任务结果、文件和指标真值。
- `health-measurements`：扩展心率合法来源及实际算法身份，维持统一指标、采集属性分类、质量空值和原提交时间口径。

## Impact

- 后端：`health-inference` 的算法注册与共享 RPPG 处理模块；`health-service` 的采集请求／内部／响应类型、任务约束及迁移、提交来源校验、结果一致性校验、健康来源映射与查询。
- API：继续使用 `/models`、`/tasks`、文件上传／下载、提交／详情及 `/measurements`；扩展面部采集枚举和零时长条件，不新增创建字段、幂等索引、RPPG 专用端点或查询筛选参数。
- 文档与验证：更新本仓库 `docs/frontend-integration.md`、OpenAPI 合同及相关算法、任务、数据库和健康查询验证；不改变旧 PPG 算法计算及历史记录。
- 外部对接：以 `/Users/junsi/project/health-cv-app/docs/development/rppg-backend-integration.md` 和原生文件编码器为输入参考，但以本次已确认规则替代交接文档中的幂等建议与中断待定项。该仓库的原生实际时长、登录门控、页面外同步及 SDK 接入是联调依赖；本仓库变更不自动修改外部仓库，也不将后端完成等同于客户端已交付。
- 不新增推理依赖、服务或配置项。用户已授权验证后在测试环境全普通渠道发布两个模型；生产部署和外部客户端真机联调仍需独立授权及相应条件。
