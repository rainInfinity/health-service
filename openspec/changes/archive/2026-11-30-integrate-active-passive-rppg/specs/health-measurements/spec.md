## MODIFIED Requirements

### Requirement: 健康记录具有稳定身份和明确来源

系统 MUST 按一个任务的一类指标生成一条统一健康记录，支持 `bloodPressure`、`heartRate`、`respirationRate`、`oxygenSaturation`、`diabetesRisk`。记录 MUST 返回稳定的 `recordId`、`taskId`、`metric`、`submittedAt`、`captureMethod`、`captureMode`、`durationMs`、`readings`、`quality`、`riskLevel`、`modelId`、`versionId`、`version`、`algorithmKey`；同一任务不同指标不得共用记录身份。algorithmKey MUST 表达该条记录的实际独立或成功成员算法，不得固定为同指标的其他算法或当前渠道版本。

#### Scenario: 同一场景产生多类记录
- **WHEN** 统一 PPG v2 的 hr、br、spo2、diabetes 四成员均成功
- **THEN** 产生四条记录，recordId 分别为 `<taskId>:heartRate`、`<taskId>:respirationRate`、`<taskId>:oxygenSaturation`、`<taskId>:diabetesRisk`，共享任务 ID，各指标身份保持稳定

#### Scenario: 场景版本与成员算法不混淆
- **WHEN** 返回统一场景任务产生的某项记录
- **THEN** modelId、versionId、version 来自任务固定的场景版本，algorithmKey 来自实际成功成员，不把场景版本描述为成员独立模型的发布版本

#### Scenario: RPPG 不被标成 PPG
- **WHEN** 主动或无扰 RPPG 成功结果产生心率记录
- **THEN** metric 仍为 heartRate、recordId 仍为 `<taskId>:heartRate`，algorithmKey 分别为 `rppg.active.offline.hr.v1` 或 `rppg.passive.offline.hr.v1`，版本字段来自该任务固定版本

### Requirement: 统一读数沿用对应算法原值和单位

readings MUST 按 code 明确读数，数值保持权威结果原值；单位沿用算法合同，不在查询中翻译、舍入、限幅或重算。血压 MUST 同任务成对返回 sbp、dbp。质量 MUST 为对应实际成功结果的 score/threshold 白名单或 null，不得制造默认分数；没有百分制评分合同的 RPPG MUST 返回 quality=null，不得将 SNR、有效窗口比例或固定数值转换成评分。非风险记录的 riskLevel MUST 为 null。

#### Scenario: 返回五类指标的读数
- **WHEN** 对应正式算法成功并具有合法结果
- **THEN** 血压返回 sbp/dbp 和 mmHg，心率返回 hr 和 beats_per_minute，呼吸率返回 br 和 breaths_per_minute，血氧返回 spo2 和 percent，风险从原结果 prob 返回 diabetes_probability 和 ratio

#### Scenario: 心率和呼吸率分别使用自身质量
- **WHEN** 独立 PPG HR、BR 或场景 hr、br 成员分别产生记录
- **THEN** 各记录使用自身成功结果的实际质量，缺失为 null；共享前置代码不要求两项同成同败

#### Scenario: 保留风险编码而不重新分级
- **WHEN** 返回有效糖尿病风险结果
- **THEN** riskLevel 保存原 risk_level 的整数编码，保留原 prob 数值，不重新计算风险档位，不返回血糖值或临床患病概率解释

#### Scenario: 血压缺少一项
- **WHEN** 某任务结果没有同次有效的收缩压或舒张压
- **THEN** 不生成该任务的血压记录，不与其他任务的读数组合

#### Scenario: RPPG 无评分而读数有效
- **WHEN** 主动或无扰 RPPG 具有合法有限心率，原文件保存了窗口 SNR，但没有百分制评分
- **THEN** 健康记录返回原 hr、beats_per_minute、quality=null 及 riskLevel=null，不因没有评分排除读数，也不补默认阈值

### Requirement: 健康记录只来自已支持的真实有效结果

系统 MUST 显式识别五个正式独立算法、PPG v2、PPG+ACC v1 场景及主动／无扰 RPPG HR v1。HR MUST 支持独立 PPG、PPG 场景 `results.hr.result.hr` 及两个 RPPG 顶层 hr；BR MUST 绑定独立 BR 或场景 `results.br.result.br`，有限且在 [8,20]，不得要求 HR 有效。场景 MUST 校验成员身份、状态和汇总结局；RPPG MUST 校验固定来源、正常结束、有效信号结论、正的有效窗口数及合法有限心率。旧融合、旧 PPG all.v1、失败、处理中、质量拒绝、示例及不支持算法 MUST 不产生记录，不重跑算法或改写结果。

#### Scenario: 独立算法成功
- **WHEN** HR、BR、血氧、血压或糖尿病的正式独立任务成功且自身载荷有效
- **THEN** 从其权威结果生成对应记录，不要求结果具有场景包装结构

#### Scenario: 场景部分成功
- **WHEN** 统一 PPG v2 的 hr 成功，br、spo2、diabetes 失败
- **THEN** 只生成心率记录，BR 失败不排除有效 HR，不为失败指标生成默认读数；反向情况同样独立判断

#### Scenario: 所有成员失败但任务汇总成功
- **WHEN** 任务为 SUCCEEDED，场景汇总为 ALL_FAILED
- **THEN** 不产生任何健康记录，既有任务详情仍可读取完整成员失败汇总

#### Scenario: 顶层失败或未结束
- **WHEN** 任务尚未成功，或因质量、技术错误、整体超时而失败
- **THEN** 不产生健康记录，不能将中途已计算成员或输出文件存在性作为成功依据

#### Scenario: 示例或不支持的历史算法
- **WHEN** 数据中存在示例执行器或当前未支持算法的成功任务
- **THEN** 健康查询排除该任务，不将模型名称或伪造载荷当作受支持算法的依据，也不影响其他合法记录的查询

#### Scenario: 两类 RPPG 心率均可读取
- **WHEN** 主动与无扰 RPPG 任务成功，权威载荷与其固定算法身份、冻结采集属性及有效结果合同一致
- **THEN** latest 和 history 均可读取相应 heartRate 记录，不依赖版本是否选择可选 hr 投影

#### Scenario: RPPG 历史载荷损坏
- **WHEN** RPPG 记录的 hr 为文本数字、布尔值或非法数值，或 source、signalStatus、validWindowCount、termination 与合法成功结果不一致
- **THEN** 在健康记录计数和分页前安全排除该任务，不发生查询类型转换异常，不返回伪心率或页内剔除造成的错误总数

## ADDED Requirements

### Requirement: 心率按采集属性分类而不拆分传感器接口

PPG 与 RPPG MUST 共用现有 heartRate 查询、hr 读数及 beats_per_minute 单位。记录 MUST 原样返回冻结采集方式、来源及实际时长，面部为 face 和 active/passive；历史缺失属性仍为 null。系统 MUST 不新增 PPG/RPPG 专用健康指标、查询端点或本次未定义的筛选参数，也不得从算法名给旧记录补造采集属性。

#### Scenario: 混合来源历史
- **WHEN** 同账号同渠道的筛选区间包含主动指尖、主动面部和无扰面部的合法心率
- **THEN** 统一返回 heartRate 记录，通过 captureMethod、captureMode 分类，同时保留各自实际 algorithmKey、固定版本和 durationMs，不默认声明跨来源读数可合并统计

#### Scenario: 最新结果跨来源选择
- **WHEN** 当前账号渠道内不同来源的合法心率具有不同 submittedAt，或提交时刻相同但任务 ID 不同
- **THEN** latest.heartRate 仍按 submittedAt、任务 ID 的稳定倒序选择一条，不按传感器拆槽，不优先固定采集来源

#### Scenario: 正常无信号不覆盖已有记录
- **WHEN** 最新正常完成的 RPPG 已上传并以 NO_VALID_SIGNAL 失败，而此前存在合法 PPG 或 RPPG 心率
- **THEN** 最新查询继续返回此前有效记录，失败任务不进入历史的 items 或 total，四文件仍可通过原任务受权读取

#### Scenario: 离线补传沿用既有时间口径
- **WHEN** 正常完成的无扰会话跨日后才提交并成功
- **THEN** 记录按服务端 submittedAt 归档、排序，保留原实际时长，不新增 capturedAt，不使用文件墙钟时间替换产品检测时间

#### Scenario: 账号与渠道仍隔离
- **WHEN** 用户查询不同账号或同账号其他渠道的心率结果
- **THEN** 新增 RPPG 来源同样不越过账号及令牌渠道边界，不参与当前记录、总数或最新选择
