# Design

## Context

动机及范围见 `proposal.md`。已核对现状：

- `health_inference.types.AlgorithmDefinition` 已支持多逻辑输入、零制品、零必需资料和独立结果校验；`InferenceOutput` 允许空输出文件集合。现有 PPG HR 校验器强制 `hr/quality` 与 `processed_ppg`，不适用于 RPPG。
- `application/tasks.py` 上传时按任务固定算法检查输入逻辑名及后缀，提交时仅检查输入齐全、可读取和渠道固定版本，不解析 CSV。`application/execution.py` 与持久化成功事务已经原子保存权威结果、状态及选中指标。
- 采集属性的请求、内部类型、任务响应、健康响应及 `health_task_measurement_valid` 数据库约束，目前仅允许接触式主动采集、严格正时长；旧请求可以不提供属性。
- `domain/measurements.py` 将同指标实际算法写在指标级定义上，查询返回该固定值。RPPG 加入后同一心率指标对应多个独立算法，必须将实际执行身份下沉到来源级。
- `QualityRejectedError` 和公开 DTO 已支持 `NO_VALID_SIGNAL/details=null`，不需要新增评分或质量原因。
- 前端原生 `RPPGSession` 已有单调时钟的正式开始边界，但当前 `session.json`、公开产物类型没有实际正式时长。`passive-capture.ts` 当前独立于认证，面部入口存在登录门控豁免；这些不代表本次登录及同步合同已经实现。
- 当前仓库的 OpenSpec 变更仅授权本仓库实施。外部 `health-cv-app` 代码不由本变更自动编辑，跨端合同及联调验收必须明确记录。

## Goals / Non-Goals

**Goals:**

- 使用既有任务、版本、权限、文件和成功事务，不引入平行结果真值。
- 校验手机产物自洽性，原精度汇总频谱心率，同时完整保留后续需要的波形和逐搏文件。
- 保持接触式合同及历史记录兼容，让新旧心率按采集属性分类、按实际算法追溯。

**Non-Goals:**

- 不上传视频、原始相机帧、人脸网格；不重做 POS、滤波、频谱、逐搏或医学质量评价。
- 不引入幂等键、文件去重、任务恢复重置、分布式锁、专用端点、服务或配置项。
- 不新增检测时间字段、健康查询筛选参数、心率类别或跨来源统计口径。
- 不接入旧 v1 三文件或旧视频，不为旧产物补文件、补时长、补归属或重算历史。
- 不在本仓库替前端实现原生时长、登录启停、持久同步队列或产品 UI；文档与联调必须指出这些外部依赖，不能以未实施的前端行为宣称验收通过。

## Decisions

### 1. 双算法定义，共用结果汇总执行器

注册 `rppg.active.offline.hr.v1` 与 `rppg.passive.offline.hr.v1`，共享 RPPG 解析、汇总和校验模块；各定义通过不可变的预期 source 绑定执行器及结果校验器，而不是复制两套实现。定义均为 `is_example=False`，必需输入 `session/pulse/hr/beat`，后缀分别为 `json/csv/csv/csv`，制品和必需资料为空，参数只接受空映射（管理 API 的 null 沿用既有归一化行为）。指标合同为 `hr/number/beats_per_minute`。

直接采用 `AlgorithmDefinition.resource_factory` 所返回的无状态执行器，不给 `OfflinePipeline` 填充无意义的预处理、推理或质检空操作。原正式离线信号算法的阶段合同保留；RPPG 定义自己的“读取校验—信号结论检查—有效窗口汇总—结果校验”阶段。正式身份不是准确性或医疗认证。

### 2. 四文件按当前原生合同严格解析

以 `RPPGSessionJsonEncoder.kt`、`RPPGCsvEncoder.kt` 为精确字段来源，使用标准 JSON 和 CSV 解析；不使用前端历史展示的有限行数读取逻辑，也不把其临时读取上限变成上传截断规则。四文件全部校验完成后才能判定合法无信号，防止损坏文件被质量拒绝掩盖。

- JSON 必须为对象，`schemaVersion=rppg-session-v2`、`complete=true`，sessionId、algorithmVersion、config.configVersion 为合法非空字符串，source 与固定算法匹配；时间、枚举、配置、计数及范围按其实际类型校验。数值不得接受布尔值、非有限值或错误类型，绝对纳秒使用十进制字符串及整数解释。
- `pulse` 表头固定为 `segmentIndex,sampleIndex,timeMs,value`；校验非负整数索引、片段内顺序、有限幅值及相对时间。将十进制 timeMs 精确换成相对纳秒，再与 sensorTimeOriginNs 相加核对范围，不能先用二进制浮点解释绝对纳秒。
- `hr` 表头固定为 `segmentIndex,windowStartNs,windowEndNs,heartRateBpm,valid,reason,spectralSnrDb`；时间使用整数，按 `segmentIndex+windowStartNs+windowEndNs` 拒绝重复身份，拒绝逆序、非法关联或不合法数值。valid 只接受原生 true/false；有效窗必须具有有限正心率，无效窗心率必须为空，SNR 允许为空但非空须有限。reason 按标准 CSV 引号规则读取，不能用字符串 split 解析。
- `beat` 表头固定为 `segmentIndex,previousPeakTimestampNs,peakTimestampNs,intervalNs,heartRateBpm`；校验片段、峰顺序、正间隔、`peak-previousPeak=interval` 及有限正心率。仅有表头合法，不从逐搏反推最终频谱结果。
- `sampleCounts` 的 pulseSamples、heartRateWindows、validHeartRateWindows、rejectedHeartRateWindows 必须与实际文件一致；segmentRanges 的片段身份、首末样本序号、首末纳秒及 sampleCount 与 pulse 一致。不能因 beat 存在给 sampleCounts 增添原生未定义计数。
- signalStatus 必须反映实际频谱／波形记录：有有效窗为 valid_heart_rate；没有有效窗但有波形或评估窗为 no_valid_heart_rate；两者均无为 no_waveform。保留冻结 config 及 algorithmVersion，不按当前手机配置回头评价旧窗口。

按行处理 CSV 并维护必要计数、片段范围和窗口身份，不加载文件副本、不插值或补零。输入损坏统一受控为 `INFERENCE.INVALID_INPUT`；若需要扩展内部 `InputErrorReason`，只添加白名单类型，不暴露内容、路径或异常正文。

### 3. 正常完成与中断是上传资格，不是心率有效性

两种来源只同步正常自动结束的完整会话。协议将 `target_duration` 视为正式测量正常到时，`observation_timeout` 视为未就绪的正常观察结束；后者可携带实际时长 0 和 no_waveform。`user_stop/page_left/app_background/interrupted` 均不具备上传资格，前端不创建任务、不上传；这保留了原生“观察超时也可发布完整文件”的合法无信号路径。

后端无法在创建前看到 session.json，不能承诺恶意或错误调用绝不创建草稿。提交继续只检查元数据及文件存在性；执行器读取完整会话后必须拒绝不具备上传资格的结束原因，不将其均值写入健康查询。该失败属于受控输入失败，不新增“中断但部分成功”的业务分支。

正常完成后即使没有有效窗也必须上传全部四文件。合法零有效窗使用现有 `QualityRejection(NO_VALID_SIGNAL, None)`；不得创建 hr=0、沿用旧心率或逐搏替代值。失败保留原始输入，任务 result=null；既有 latest 自动继续返回此前有效记录。

### 4. 实际时长必填，零值与缺失有不同含义

通用提交仍接受可空 measurement 以兼容旧调用；RPPG 在应用提交检查中必须提供非空 measurement，其中 captureMethod=face、captureMode 与固定算法一致、durationMs 为有符号 64 位范围内的严格非负整数。face 不允许用于既有接触式算法，passive 不自动开放给其他算法。

请求、内部 DTO、任务详情及健康响应均同步扩展。数据库的成组约束为：三字段全部 null；或者接触式 active 且 durationMs>0；或者 face 的 active/passive 且 durationMs>=0。非空组都要求三字段非 null，草稿继续禁止冻结属性。数据库不通过跨表条件推断任务算法，算法与属性的绑定在提交层检查。

实际正式时长由原生在正式测量开始及逻辑停止边界用同一单调时钟确定，以整毫秒传递；未进入正式测量为 0，不包括授权、相机打开、观察及异步文件收尾，不用目标时长或墙钟差替代。手机必须保证这个实际值可供完成后同步及进程恢复读取；本后端输入合同不擅自给现有 v2 session.json 增加必需字段，不从脉搏跨度推断时长。

来源一致性采用两段验证：提交时检查固定算法与 measurement；执行时各算法检查 session.source 与预期 source，再由来源绑定的结果校验器检查 payload。这样不必为了重复传递采集属性而扩展公共 InferenceInput，也不把业务归属塞入私有 clientMetadata。

### 5. 固定成功载荷，无重复文件或质量评分

成功 payload 精确公开以下字段：

```json
{
  "hr": 72.375,
  "sessionId": "example-session-id",
  "source": "active",
  "validWindowCount": 4,
  "algorithmVersion": "example-native-version",
  "configVersion": "rppg-experiment-v2-3s",
  "termination": "target_duration",
  "signalStatus": "valid_heart_rate"
}
```

示例不代表部署数据。hr 为全部合法有效窗口的等权算术平均，validWindowCount 是实际数量，不按 SNR、长度或片段加权，不舍入、限幅或套用 PPG 的百分制门槛。汇总可采用稳定浮点求和，跨端对照使用明确的浮点容差，而不是显示精度。

`metrics={"hr": payload.hr}`，`output_files={}`。结果校验器同时限制字段、source、合法完成原因、valid_heart_rate、正的有效窗数量、有限正心率及指标一致性；不能复用 PPG HR 的 result_validator。现有执行成功事务继续保存 Task.result_payload、SUCCEEDED 和发布版本选中的 TaskMetric，原始输入留在任务输入区供受权下载。

### 6. 同一健康指标，来源级解释

`MeasurementSource` 承担任务算法、结果路径及实际独立／成员算法身份。保留各既有来源路径和成员准入逻辑，将指标级固定 algorithm_key 的使用迁移到来源，所有调用方一起更新，不保留错误默认或兼容别名。通过来源条件的数据库 CASE 选择载荷及实际 algorithmKey，在计数、分页前完成有效性筛选。

heartRate 增加两个 RPPG 顶层 hr 来源；结果 source、signalStatus、validWindowCount、termination 与固定身份一致才准入。RPPG 来源不读取百分制 quality，健康 quality 固定为 null；PPG 各来源仍按原合同公开实际评分。历史损坏 JSON 必须安全排除，不让字符串数字、布尔值或错误类型触发 SQL 异常。

公开分类仍是 captureMethod 与 captureMode，不新增 ppgHeartRate/rppgHeartRate；algorithmKey 用于真值解释及版本追溯。latest 不拆成主动、无扰两个槽，仍按 submittedAt 和任务 ID 选择全部合法心率中的最新值；history 同样统一返回，消费者用属性分类且不默认跨来源统计。没有新筛选参数，原账号、渠道隔离、五指标键和可选投影无关性保持。

### 7. 客户端合同与非幂等恢复边界

正式文档明确原生文件 kind 到上传 logicalName 的映射：session→session、pulse→pulse、heart-rate→hr、instant-heart-rate→beat；用 JSON 文件名与 MIME 上传 session，其他为 CSV。先等待四份回执再提交 measurement；详情没有 selectedInputs，不能假定可从服务端重建本地回执。

正常完成后的同步必须独立于页面，记录 sessionId、source、原账号及渠道、实际时长、四文件路径、已知 taskId、上传回执及同步进度。只在原账号渠道认证有效时继续，账号切换不能重新归属；持久回执存在时找回原任务，DRAFT 才能继续上传，SUBMITTED/RUNNING 查询状态，终态不重复提交。采集产品入口要求登录，但登录不隐式开始采集。

按用户决定，创建仍只接收 modelId、每次创建返回 201。本地串行和持久进度只降低重复风险，不是服务端幂等；创建成功但响应丢失仍可能重复任务，文档必须写明，不能悄悄加入 sessionId 索引、重复记录合并或相近时间匹配。模型切版仍使旧草稿失败，不自动换任务或复活草稿。旧账号归属、登出后的无扰启停和本地文件清理策略不在本后端变更中作新产品决定；跨端接入必须确保这些边界不会造成跨账号上传，不能将未确认策略当作已实现。

### 8. 模型发布及环境边界

先部署受控算法及迁移，再通过既有管理能力创建上述两个 modelCode 的版本 1.0.0、绑定 hr 指标并发布。空制品是正式合同，不上传占位文件。先核对既有 hr 指标的 number/beats_per_minute 合同，不能为本次修改其他已发布模型的指标或渠道选择。

用户已授权验证后将两个版本配置到测试环境全部五个普通渠道 `android-cn/android-intl/ios-cn/ios-intl/wxapp`，不配置 `manager`。文档给出可复现管理步骤及逐渠道目录校验；目录开放不代表其他平台原生采集已交付，生产及真机联调不在此授权内。前端只使用目录实际 modelId，不硬编码示例 ID 或自行传版本。

## Risks / Trade-offs

- [放弃创建幂等仍可能产生重复任务和健康记录] → 明示已接受风险，保留已知 taskId 及上传回执，不将本地防重复称为保证。
- [后端无法证明手机测量真伪或算法准确性] → 只校验合同自洽，保留来源、原生算法及配置版本，不宣称医学有效。
- [前端当前缺实际时长、登录门控及持久同步] → 正式合同和联调交付清单明确列出；后端验收与真实设备跨端验收分开记录，禁止用配置时长替代。
- [无扰补传使检测归档到提交日，甚至成为最新记录] → 沿用既有 submittedAt 规则并告知客户端，不在本次改变全指标时间语义。
- [统一查询混有不同采集来源] → 返回真实采集属性及算法身份，分类展示，不自动承诺数值可比较或跨来源聚合。
- [宽松修改枚举但遗漏数据库或响应会导致已提交任务无法读取] → 请求、内部 DTO、持久约束、任务详情及健康响应同批迁移并覆盖读取验证。
- [失败任务仍长期保留四文件，重传还会保留历史副本] → 明确沿用既有存储策略，不擅自清理原始数据或新增保留期。

## Migration Plan

1. 在开发数据库迁移前后验证旧约束行为及历史记录保持；新增约束仅放宽 face 合法分支，不回填旧属性、不修改结果或投影。
2. 部署同时理解新枚举、两算法结果和查询来源的 API／执行进程；混合版本期间不要开放新模型入口，旧 worker 不能领取未知算法。
3. 运行针对性算法、提交、数据库、健康查询和 API 合同验证，覆盖无输出文件成功及合法无信号失败；无需为本变更执行无关全仓检查。
4. 更新 `docs/frontend-integration.md` 及生成的 OpenAPI；明确与外部交接文档不同的无幂等、不中断上传和实际时长规则。
5. 按本次明确授权在测试环境发布并配置到五普通渠道，逐渠道验证目录，验证四文件任务、失败文件下载及 latest/history；使用前端提供的真实正常完成产物验证数值，不把工程输入等同于医学验证。
6. 发布前确认前端已满足实际时长和同步合同；若未满足，不开放产品入口、不宣称端到端完成。真实手机的登录、正常无信号上传、离线恢复及中断零请求需跨仓库联调证明。
7. 回滚优先关闭客户端新 RPPG 入口并停止新流量，保留已提交任务解释能力直至排空，所有历史结果与文件继续保留。存在 face/passive/零时长记录时不得直接逆迁移旧约束或回退无法读取它们的服务；不得通过删除数据实现回滚。
