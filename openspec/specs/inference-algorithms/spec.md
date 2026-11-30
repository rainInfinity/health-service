# inference-algorithms Specification

## Purpose

为业务服务与独立计算建立稳定的数据和错误契约，使 service 能根据固定版本准备输入并解释结果；以正式算法实现和受控测试输入验证链路，不把未实现算法或未经临床验证的数值当作真实健康预测。

## Requirements

### Requirement: 算法契约独立于业务框架
计算接口 MUST 声明所需输入文件、制品、资料字段、参数和结果规则，只接收已准备的文件引用、固定参数及资料快照，返回完整结果、可投影值和允许的输出文件；不得依赖业务 ORM、HTTP 请求或读取实时资料。

#### Scenario: 在非 Web 环境执行
- **WHEN** 独立执行环境向合法算法提供固定输入、参数和快照
- **THEN** 算法可以按其契约执行，不需要 HTTP 请求或数据库用户资料查询

#### Scenario: 快照缺少算法必需资料
- **WHEN** 算法要求的资料字段在已提交快照中缺失
- **THEN** 计算准备阶段返回明确资料失败，不能读取实时资料或以未知默认值掩盖缺失

### Requirement: 算法注册受控且版本解释稳定
系统 MUST 仅接受受控注册且具有可执行实现的算法标识，注册元数据说明示例属性和输入输出规则；未知或未实现标识不能用于发布可执行版本。新正式算法标识 MUST 使用 `<传感器集合>.<采集模式>.<处理模式>.<输出>.v<正整数实现修订号>`，不注册无修订号或 `latest` 别名。不兼容契约或需要保留旧行为的计算规则变化 MUST 使用新实现修订，不能改变旧已发布版本的解释；仅改变既有参数值或制品且解释方式不变时允许复用实现。

#### Scenario: 使用未实现正式算法
- **WHEN** 管理人员请求发布只有接口模板而没有真实实现的正式心率／呼吸率算法
- **THEN** 系统拒绝发布，不以示例或空实现替代正式执行器

#### Scenario: 同版本历史任务解释
- **WHEN** 查询或恢复一个已提交固定版本任务，同时系统已增加其他算法版本
- **THEN** 该任务仍使用原标识的输入输出契约，不因新增算法而改变结果含义

#### Scenario: 多个实现修订同时可用
- **WHEN** 系统已注册同一算法类别的两个实现修订，两个模型发布版本分别固定引用它们
- **THEN** 每个任务按自身固定版本选择对应实现，不读取渠道当前选择或自动解析为最新修订

#### Scenario: 请求无修订号别名
- **WHEN** 新正式版本使用 `ppg.active.offline.hr`、`ppg.active.offline.br` 或带 `latest` 的未注册别名发布
- **THEN** 发布被拒绝，不能静默替换为独立 v1 执行器

#### Scenario: 发布已移除的诊断标识
- **WHEN** 管理人员请求创建或发布使用 `hr_br.example` 的模型版本
- **THEN** 系统将该标识视为未注册算法并拒绝，不提供诊断执行器或将其路由到正式 PPG v1

### Requirement: 正式离线计算遵循统一的阶段与门禁

正式离线信号计算 MUST 按读取与校验输入、预处理、质量检测、原始推理、结果后处理、成功输出的顺序执行。质量检测和后处理 MUST 使用该固定版本的规则，不设置跨算法默认评分或范围。任一阶段失败 MUST 终止对应单算法调用的后续阶段；未执行质检不得表示质量通过。任务的输入、波形、评分、预测和输出引用 MUST 相互隔离。场景算法 MUST 调用已注册成员的完整计算链，成员失败仅终止该成员，不阻止场景继续执行其他成员，不新增场景通用质量门禁。仅汇总手机已计算结果的 RPPG MUST 使用自身的输入校验、信号结论检查、有效频谱窗口汇总及结果校验流程，不重做信号处理、评分或伪装成执行过服务端推理。

#### Scenario: 质量拒绝阻止推理和成功输出
- **WHEN** 质量检测明确拒绝当前单算法输入
- **THEN** 该单算法调用不进入推理、后处理或成功输出，也不留下属于该调用的成功指标或权威输出文件

#### Scenario: 后处理先于结果组织
- **WHEN** 原始预测被固定后处理规则调整
- **THEN** 完整成功结果和实际产生的投影指标均使用同一份处理后数值

#### Scenario: 相邻任务不能继承阶段数据
- **WHEN** 同一实现先后执行两个输入和输出目录不同的任务
- **THEN** 第二个任务不继承第一个任务的评分、波形、预测或文件引用

#### Scenario: 场景成员拒绝不阻止其他成员
- **WHEN** PPG 场景中的一个成员报告质量拒绝，其他成员尚未执行
- **THEN** 拒绝成员不再计算，其余成员仍各自执行完整计算链，场景不沿用失败成员的质量结论

#### Scenario: RPPG 只解释已完成的手机产物
- **WHEN** RPPG 任务提供手机已定稿的波形、频谱窗口、逐搏和会话信息
- **THEN** 服务端按 RPPG 合同校验及汇总，不重新滤波、重采样、计算频谱或生成百分制质量评价，也不改变既有 PPG 计算链

### Requirement: 独立 HR 与 BR v1 接受明确的单块 PPG 输入
正式 `ppg.active.offline.hr.v1` 与 `ppg.active.offline.br.v1` MUST 要求 `ppg` CSV、空参数、零制品和零必需健康资料，身份 MUST 为 `isExample=false`。CSV MUST 包含有限且严格递增的毫秒 `timestampFrame` 与恰好一组完整 RGB 或 YUV 通道；可选 `blockIndex` 每行 MUST 为整数 `0`。输入不满足条件 MUST 明确失败，不选块、融合、插值或补齐。两实现 MUST 同源复用共享输入、预处理、PPG 质量和 CSV 输出模块，不复制前置规则或跨任务共享本次状态。

#### Scenario: 接受 RGB 和 YUV 单块记录
- **WHEN** 输入分别使用 `avgR,avgG,avgB` 或 `avgY,avgU,avgV` 的完整通道组，时间轴与数据满足单块执行条件
- **THEN** 两类输入均能进入实际计算；缺少可选帧编号、块编号或客户端元数据不单独阻止执行

#### Scenario: 明确拒绝多块数据
- **WHEN** 同一帧存在多条块记录，或存在不为整数 `0` 的 `blockIndex`
- **THEN** 算法报告 `INFERENCE.INVALID_INPUT` 和受控输入原因，不把多块行串成时间采样，也不静默选择块

#### Scenario: 输入格式或执行条件无效
- **WHEN** CSV 缺列、通道组不完整或同时提供两组通道，数值非有限，时间轴不严格递增，或数据不足以执行所需处理
- **THEN** 算法报告相应的输入错误，不伪造成功数值或默认质量结论

### Requirement: 独立 HR 与 BR v1 依据实际输入分别估计
HR v1 MUST 仅执行心率推理，BR v1 MUST 仅执行呼吸率推理，不相互调用速率估计作为成功条件。两者 MUST 固定原信号提取、预处理与聚合规则，不接受改变计算含义的非空参数。HR 使用 `0.75–4 Hz` PPG，BR 使用 `0.1–0.5 Hz` 呼吸波；二者均使用实际 PPG 质量门禁。正式身份不表示医学准确性认证。

#### Scenario: 不同可用心率分量产生对应估计
- **WHEN** 两份满足质量条件的确定性合成输入具有不同的已知心率分量
- **THEN** 原始心率估计分别反映各自输入，并可在明确容差下与旧计算链对照，不返回同一固定心率

#### Scenario: 正式执行器可发布
- **WHEN** 模型版本分别引用独立 HR 或 BR 完整 v1 key，空参数、零制品且只选择对应指标
- **THEN** 版本可按既有发布规则发布，目录和任务公开 `isExample=false`，零制品不阻止执行


### Requirement: 独立 HR 与 BR v1 使用实际 PPG 质量门禁
两算法 MUST 使用同源共享的预处理 PPG 质量策略与固定阈值 `70`，严格低于阈值时以 `LOW_SCORE` 和实际比较值终止。等于阈值允许继续，但不保证推理成功。非法评分或意外异常 MUST NOT 补成零分、满分或自动解释为 `NO_VALID_SIGNAL`；共享代码不表示共用某次任务或成员的质量结论。

#### Scenario: 低于阈值拒绝
- **WHEN** 本次实际质量分数为 `69.999`
- **THEN** 对应算法报告 `LOW_SCORE`，保留 `69.999` 与 `70`，不进入该项速率估计

#### Scenario: 达到阈值继续
- **WHEN** 本次实际质量分数为 `70` 且其他执行条件有效
- **THEN** 质量门禁允许进入推理，后续仍须通过结果有效性检查

#### Scenario: 非法质量分数不成为质量结论
- **WHEN** 质量计算产生无法明确归因的 NaN 或无穷值
- **THEN** 算法按执行或契约错误终止，不生成成功质量信息，也不报告虚构的低分拒绝

### Requirement: BR v1 限制有限结果且 HR v1 独立校验
各独立算法 MUST 在输出前确认自身原始速率有限，NaN 或正负无穷 MUST 以 `RESULT.INVALID_OUTPUT` 失败且不造数。有限 BR MUST 限制到闭区间 `[8,20]`，低于 `8` 取 `8`、高于 `20` 取 `20`、区间内保留原值，不补 `12` 或新增舍入；有限 HR MUST 保留原估计，不新增限幅。HR MUST NOT 校验 BR 或因 BR 失败终止。

#### Scenario: 超过 BR 上限
- **WHEN** 独立 HR 原始值为有限 `72.5`，独立 BR 原始值为有限 `24`
- **THEN** 两个结果分别为 HR `72.5`、BR `20`，各投影与自身结果一致

#### Scenario: 等于或低于 BR 上限
- **WHEN** 独立 BR 原始值为 `8`、`20` 或 `12.1356`
- **THEN** BR 分别保留这些原值，独立 HR 不受其范围处理影响

#### Scenario: 低于 BR 下限
- **WHEN** 独立 BR 原始值为有限 `6`
- **THEN** BR 完整结果与投影均为 `8`，不需要 HR 估计作为前提

#### Scenario: 非有限结果不得被截断隐藏
- **WHEN** 独立 BR 原始值为正无穷或 NaN，或独立 HR 自身原始值非有限
- **THEN** 对应单算法失败，无指标或权威输出，不通过限幅隐藏；其他独立算法及场景其他成员不受该结果错误影响

### Requirement: 独立 HR 与 BR v1 仅返回自身指标与波形
HR 计算载荷 MUST 恰含有限 `hr` 与实际 `quality`，仅投影 `hr/number/beats_per_minute` 并输出 `processed_ppg`（`ppg-processed.csv`，`timestamp,ppg`）；BR 载荷 MUST 恰含有限 `br` 与实际 `quality`，仅投影 `br/number/breaths_per_minute` 并输出 `processed_rsp`（`rsp-processed.csv`，`timestamp,rsp`）。成功数值 MUST 与投影一致，不允许 nullable 指标、另一指标或内部 `failures`。文件 MUST 保留输入毫秒时间轴与逐帧信号，通过受保护引用提供，不暴露路径。独立失败 MUST 为任务 `FAILED/result=null`，无部分成功。

#### Scenario: 成功结果和输出文件可核对
- **WHEN** 独立 HR 与 BR 分别成功，版本各选择自身指标
- **THEN** 各任务只包含自身速率与质量，分别授权下载自身 PPG 或呼吸波，不要求另一个任务成功

#### Scenario: 不允许越权下载
- **WHEN** 其他用户或不匹配渠道请求该任务的处理后文件
- **THEN** 沿用既有任务所有权检查拒绝访问，不因正式算法新增而公开健康数据

### Requirement: 示例身份不可由客户端隐藏
系统 MUST 根据算法定义的 `isExample` 字段在可用模型、任务摘要和任务详情中公开身份；成功结果保留示例标志。客户端参数、模型名称或版本名称 MUST NOT 改变算法定义的身份。

#### Scenario: 将示例版本命名为正式版本
- **WHEN** 算法定义将 `isExample` 设置为 `true`，但模型名称不含示例标识
- **THEN** 模型及任务仍返回 `isExample=true`，名称不能掩盖非临床用途


### Requirement: 运行时复用资源不混入任务状态
系统 MUST 按固定版本复用可重复使用的计算资源，任务专属路径、资料、输出和质量状态不得保存在共享运行时实例；仍被渠道或未终结任务使用的版本资源不能因切换被错误卸载，释放实例不删除制品。

#### Scenario: 同版本多个任务
- **WHEN** 同一版本先后或并发处理两个输入和输出目录不同的任务
- **THEN** 可复用资源保持共用，但各任务输入诊断、资料和输出引用相互独立

#### Scenario: 切换后旧任务仍待执行
- **WHEN** 渠道已经切换到新版本，旧版本仍有已提交或运行任务
- **THEN** 旧任务仍可以使用旧版本资源完成；排空后卸载实例也不删除旧制品或历史结果

### Requirement: 质量拒绝以受控原因表达
独立计算契约 MUST 允许算法通过受控原因及对应的类型化明细报告质量拒绝，而不要求所有算法计算分数。首批原因 MUST 包括 `LOW_SCORE` 和 `NO_VALID_SIGNAL`；后者只表示算法依据自身明确规则确认没有可用信号，明细为 `null`。未执行质检 MUST NOT 被解释为质量通过或默认满分。

#### Scenario: 报告有评分的质量拒绝
- **WHEN** 算法实际得到分数 40、通过阈值 70，并据此拒绝继续计算
- **THEN** 拒绝原因是 `LOW_SCORE`，明细包含本次实际分数和阈值

#### Scenario: 报告不依赖评分的质量拒绝
- **WHEN** 算法依据自身明确规则判定没有可用信号，但没有计算质量分数
- **THEN** 可以报告 `NO_VALID_SIGNAL` 且明细为 `null`，不要求或补造分数与阈值

#### Scenario: 算法没有执行质量检查
- **WHEN** 一个已注册算法没有执行质量检查
- **THEN** 系统不为其生成默认质量通过、默认 100 分或虚构的质量拒绝

### Requirement: 低分拒绝使用有效的实际比较值
`LOW_SCORE` 明细 MUST 同时提供有限数值 `score` 和 `threshold`，排除布尔值、字符串、NaN 和无穷值，并满足 `score < threshold`。系统 MUST 保留实际比较值，不在比较或保存前四舍五入；量表和阈值由具体算法的固定版本定义，不设置跨算法默认阈值。

#### Scenario: 分数等于或高于阈值
- **WHEN** 试图报告分数等于或高于本次阈值的 `LOW_SCORE` 拒绝
- **THEN** 该拒绝不符合契约，不能保存成可信的低分拒绝；通过质量门槛本身也不保证后续计算成功

#### Scenario: 评分明细包含非法数值
- **WHEN** 拒绝明细缺少分数或阈值，或提供布尔值、字符串、NaN、正负无穷值
- **THEN** 该明细被视为契约错误，不以零、默认阈值或低质量结论替代

#### Scenario: 接近阈值的有效低分
- **WHEN** 算法使用实际分数 69.999 与阈值 70 比较后拒绝
- **THEN** 拒绝保留这两个原始比较值，不因展示精度将其改为相等

### Requirement: 质量拒绝不得替代输入和程序错误
算法 MUST 只在明确确认质量要求不满足时报告受控质量拒绝；文件格式不符合输入契约仍属于输入失败，未预期异常及无法明确归因的非法评分仍属于执行或契约错误。未知原因及原因与明细不匹配 MUST NOT 被默认解释为质量拒绝。

#### Scenario: 文件不符合输入契约
- **WHEN** 文件缺少规定列、时间戳无效或原始通道含非有限数值
- **THEN** 系统按输入契约报告 `INFERENCE.INVALID_INPUT`，不将这些情况自动改写成质量拒绝

#### Scenario: 质量计算发生意外异常
- **WHEN** 质量计算抛出未预期的第三方库异常，或产生无法明确归因的 NaN
- **THEN** 系统不据异常类型或异常文案推断 `NO_VALID_SIGNAL`，也不伪造低分

#### Scenario: 原因与明细不匹配
- **WHEN** 拒绝使用未知原因、为 `LOW_SCORE` 缺省明细，或为 `NO_VALID_SIGNAL` 填入评分明细
- **THEN** 该拒绝被视为契约错误，不成为可信的质量拒绝

### Requirement: 首个质量拒绝终止本次计算
单算法执行 MUST 在报告首个明确质量拒绝后终止本次调用，不继续预测或生成成功结果，也不为收集更多原因而继续执行该成员的后续检查。质量拒绝仅说明触发终止的原因，不代表已完成所有输入的质量评价。场景中的成员质量拒绝 MUST 作为该成员失败汇总，不要求终止其他成员或将整个场景直接标记为质量拒绝。

#### Scenario: 预测前明确拒绝
- **WHEN** 单算法在预测前报告一个合法质量拒绝
- **THEN** 该调用不再进入预测或后续检查，不返回该成员的部分成功结果

#### Scenario: 场景不为拒绝成员收集额外原因
- **WHEN** 场景成员报告首个质量拒绝
- **THEN** 场景保存其受控原因并继续其他成员，不再次运行该成员或继续其内部检查

### Requirement: 算法可选择读取可选客户端元数据
系统 MAY 将任务提交时冻结的客户端元数据作为可选推理输入提供给算法。客户端元数据缺失 MUST NOT 被视为缺少必需健康资料，也 MUST NOT 单独阻止未依赖该元数据的算法执行；依赖特定键的算法 MUST 在自身稳定契约中定义该键的用途、类型校验及缺失时行为。

#### Scenario: 算法不依赖客户端元数据
- **WHEN** 任务未提交客户端元数据，或当前算法不读取该数据
- **THEN** 算法仍可按文件、固定参数和健康资料契约执行，缺失元数据不触发必需资料失败

#### Scenario: 算法读取已冻结元数据
- **WHEN** 已注册算法声明读取客户端元数据中的特定键，且任务提交时保存了该键
- **THEN** 算法获得该任务提交时冻结的值，而不是实时请求、用户资料或后续任务数据

#### Scenario: 算法遇到缺失或不合法的可选键
- **WHEN** 算法声明使用的可选键缺失或类型不符合其契约
- **THEN** 算法按自身声明的缺失行为处理，并拒绝不符合该键类型的值；不得假设客户端数据可信或用其绕过访问控制

### Requirement: 血氧 v1 接受单块 PPG 输入
正式算法 `ppg.active.offline.spo2.v1` MUST 要求逻辑名 `ppg`，不要求健康资料或客户端元数据。CSV MUST 包含有限且严格递增的毫秒时间戳 `timestampFrame` 和恰好一组完整 RGB 或 YUV 通道。每帧 MUST 仅有一行；可选 `blockIndex` 存在时 MUST 为整数 0。数据不足或采样率不支持执行时 MUST 报告明确输入错误，不选块、融合、插值或补齐。

#### Scenario: 只使用 PPG 文件
- **WHEN** 任务提供满足条件的 YUV PPG CSV，另有未声明的传感器数据或无关列
- **THEN** 血氧只使用 PPG 契约声明的数据，不要求 ACC、frame 文件或从文件名推断算法版本

#### Scenario: 拒绝不满足输入条件的数据
- **WHEN** 输入缺列、通道不完整或两组同时存在、含非有限值、时间轴不严格递增、含多块记录，或不足以生成一个完整窗口
- **THEN** 计算以 `INFERENCE.INVALID_INPUT` 和对应受控原因终止，不生成血氧值

### Requirement: 血氧 v1 固定特征和归一化解释
血氧 v1 MUST 固定窗口 450 个样本、步长 75、不开启差分，拒绝改变计算解释的未声明参数。它 MUST 按迁移基线执行颜色转换、九通道构建、滑窗特征提取、按清单排序和稳定特征筛选，并在当前任务窗口间执行旧标准化和归一化规则。内部特征重采样属于固定计算规则，不得替换为采集补救或跨任务拟合。

#### Scenario: 窗口与任务内计算一致
- **WHEN** 合法输入含 929 个样本且通过质量门禁
- **THEN** 生成起点为 0、75、150、225、300、375、450 的 7 个窗口，特征归一化不读取其他任务的数据

#### Scenario: 保留单窗口解释
- **WHEN** 输入只能生成一个窗口且其余执行条件有效
- **THEN** 该窗口沿用旧归一化产生全零模型输入的行为，不新增第二窗口、跨任务统计或静默改用另一归一化方式

#### Scenario: 拒绝改变固定规则的参数
- **WHEN** 发布或执行时提供 `window_size`、`step_size`、`apply_diff` 等未声明参数
- **THEN** 系统拒绝配置，不悄悄覆盖固定规则

### Requirement: 血氧版本要求安全且配套的模型制品
血氧 v1 MUST 要求 `spo2`、`feature_names`、`stable_features` 三个制品。特征清单 MUST 是有序且无重复的字符串列表，稳定特征 MUST 全部存在于完整清单，执行时选择顺序 MUST 与稳定清单一致。正式执行 MUST NOT 对清单进行可执行对象反序列化。模型不兼容、清单无效或维度不匹配 MUST 按制品错误终止，不截断、补列或改用默认模型。

#### Scenario: 清单顺序影响输入
- **WHEN** 稳定清单顺序与完整清单中的位置顺序不同
- **THEN** 模型输入按稳定清单顺序选择，不排序或改按完整清单顺序选择

#### Scenario: 制品不兼容
- **WHEN** 清单含重复或未知稳定特征，或模型输入宽度与稳定特征数不符
- **THEN** 执行以 `INFERENCE.INVALID_ARTIFACT` 终止，不运行不匹配的模型

#### Scenario: 不加载旧可执行清单
- **WHEN** 正式版本提交旧的可执行对象清单而非受支持的数据清单
- **THEN** 系统拒绝无效制品，不在任务运行时反序列化执行其中对象

### Requirement: 共享特征计算基线保持版本兼容
系统 MUST 为共享的第三方特征实现保留可核验的源码及依赖基线，不以未经确认的上游版本号冒充准确来源。共享库或依赖更新 MUST NOT 静默改变已发布血氧修订的特征解释；改变解释时 MUST 使用新实现修订或保留原执行环境。缺失依赖、导入失败和未预期程序异常 MUST NOT 被当作正常特征退化、质量拒绝或成功预测。

#### Scenario: 依赖故障不产生补零成功
- **WHEN** 特征依赖加载失败或计算抛出未预期异常
- **THEN** 任务报告受控执行失败，不以缺失生物标志物全部补零的方式继续产生成功结果

#### Scenario: 共享依赖更新影响旧算法
- **WHEN** 更新共享特征库或依赖导致同一固定输入的旧修订特征解释变化
- **THEN** 该更新不能直接覆盖旧修订执行基线，必须隔离新修订或保留原环境

### Requirement: 血氧 v1 使用实际质量分数执行门禁
血氧 v1 MUST 对旧规则预处理后的 PPG 计算实际质量分数，使用阈值 70；分数严格小于 70 时 MUST 以 `LOW_SCORE` 及实际分数和阈值终止，不执行窗口特征提取、预测或成功输出。分数等于阈值允许继续。非法评分和未预期异常 MUST NOT 补成零分、满分或自动推断为无可用信号。

#### Scenario: 门禁阈值两侧
- **WHEN** 本次实际分数分别为 69.999 和 70
- **THEN** 前者低分拒绝且保留原比较值，后者允许进入后续计算但不保证最终成功

#### Scenario: 评分非法
- **WHEN** 评分为 NaN 或无穷，或评价过程发生未预期异常
- **THEN** 系统按执行或契约错误终止，不伪造质量拒绝或通过结论

### Requirement: 血氧 v1 先校验预测再取最大值并限幅
血氧 v1 MUST 要求模型为每个窗口输出一个有限数值。空预测、窗口数量不匹配、不支持的形状及任一非有限预测 MUST 以 `RESULT.INVALID_OUTPUT` 终止。合法预测 MUST 先取窗口最大值，再截断到 `[90, 100]`，不得先限幅掩盖非法输出、改用均值或补默认值。

#### Scenario: 最大值聚合与范围处理
- **WHEN** 合法窗口预测分别为 `[91, 96.5, 94]`、`[85, 88]`、`[101, 103]`
- **THEN** 最终血氧分别为 96.5、90、100，完整结果保留各自原始有限窗口预测

#### Scenario: 空预测拒绝
- **WHEN** 模型未返回预测元素
- **THEN** 任务以 `RESULT.INVALID_OUTPUT` 终止，不返回 90、100 或其他默认血氧

#### Scenario: 非有限值不得被范围处理隐藏
- **WHEN** 任一窗口预测为 NaN、正无穷或负无穷，即使其他窗口预测有限
- **THEN** 整个结果拒绝，不先筛掉无效窗口或将无穷截成范围端点

#### Scenario: 预测数量与窗口不匹配
- **WHEN** 7 个窗口未得到恰好 7 个标量预测
- **THEN** 结果拒绝，不广播、截断或推测缺失预测

### Requirement: 血氧 v1 输出一致的指标和受保护波形
血氧 v1 成功结果 MUST 包含有限的 `spo2`、实际质量信息、原始窗口预测及对应起点；`spo2` 投影 MUST 使用同一最终数值，单位为 `percent`。成功执行 MUST 输出逻辑名 `processed_ppg` 的 CSV，时间轴与处理后信号一一对应。结果 MUST NOT 暴露本地绝对路径，下载 MUST 复用任务所有权和渠道检查。

#### Scenario: 完整结果与投影一致
- **WHEN** 有限窗口最大值为 103 且模型版本选择投影 `spo2`
- **THEN** 完整结果和指标均为 100，原始窗口预测不被改写为 100，处理后 PPG 可通过受保护文件引用获取

#### Scenario: 相邻任务与版本不混用
- **WHEN** 不同输入任务交错使用两个模型发布版本
- **THEN** 每个任务使用自身版本资源和调用内数据，窗口预测、质量信息和输出文件不会继承另一任务的数据

#### Scenario: 越权下载拒绝
- **WHEN** 非任务所有者或不匹配渠道请求处理后 PPG
- **THEN** 沿用现有权限检查拒绝，不因血氧输出新增公开文件路径

### Requirement: 糖尿病风险 v1 使用单块 PPG 和固定版本模型
正式算法 `ppg.active.offline.diabetes.v1` MUST 要求输入逻辑名 `ppg` 和 ONNX 制品逻辑名 `diabetes`，不要求健康资料或客户端元数据，不接受改变计算规则的参数。PPG CSV MUST 使用严格递增的有限毫秒时间戳 `timestampFrame` 和恰好一组完整 RGB 或 YUV 通道，每帧一行；可选 `blockIndex` MUST 为整数 0。无效输入 MUST 明确失败，不选块、补齐、插值或自动排序。

#### Scenario: 无资料执行合法输入
- **WHEN** 任务提供合法单块 RGB 或 YUV PPG、固定模型且参数为空，未提供健康资料和客户端元数据
- **THEN** 算法允许进入实际计算，公开 `isExample=false`，不要求 ACC 或其他传感器文件

#### Scenario: 输入无法执行
- **WHEN** 输入缺列、通道组不完整或同时存在、数值非有限、时间轴不严格递增、多块记录，或长度及采样率不足以执行固定处理
- **THEN** 算法报告 `INFERENCE.INVALID_INPUT` 及受控原因，不生成风险概率或分类

#### Scenario: 拒绝改变固定解释
- **WHEN** 发布或执行提供质量阈值、滤波、特征选择或风险阈值等未声明参数
- **THEN** 系统拒绝参数，不静默替换 v1 固定规则

### Requirement: 糖尿病风险 v1 保持整段特征解释与模型配套
糖尿病风险 v1 MUST 固定迁移基线的颜色转换、预处理、整段生物标志物统计及 918 维 float32 特征语义和顺序，不改用滑窗、任务间拟合或血氧特征。制品 MUST 与该输入及已核验的糖尿病类别概率输出相容；不相容制品 MUST 以 `INFERENCE.INVALID_ARTIFACT` 终止。特征退化 MUST 按已核验基线处理，不以补零、裁列、默认预测或吞掉程序异常制造成功。

#### Scenario: 特征语义保持一致
- **WHEN** 同一固定可用采集样本分别运行已记录的旧版基线和新实现
- **THEN** 新实现的特征名称与顺序一致，波形、质量分数、特征和概率在经定位解释的浮点容差内一致，不能只用特征宽度相同证明兼容

#### Scenario: 模型输入或概率输出不配套
- **WHEN** 制品输入宽度不为 918、类型或结构不匹配，或不能按已核验类别映射提取目标概率
- **THEN** 资源准备以 `INFERENCE.INVALID_ARTIFACT` 失败，不选择任意输出列继续计算

#### Scenario: 计算故障不变成特征退化
- **WHEN** 特征依赖缺失、导入失败或发生未预期程序异常
- **THEN** 任务按受控执行失败终止，不补零继续预测，也不伪造质量拒绝

### Requirement: 糖尿病风险 v1 在特征计算前执行实际质量门禁
糖尿病风险 v1 MUST 使用预处理后 PPG 的实际质量分数和固定阈值 70；严格低于 70 时 MUST 以 `LOW_SCORE` 及原始分数、阈值终止，在特征提取、模型推理和成功输出之前拒绝。分数等于 70 允许继续，但不保证计算成功。非法评分和意外异常 MUST NOT 补为零分、满分或默认 `NO_VALID_SIGNAL`。

#### Scenario: 评分低于阈值
- **WHEN** 实际评分为 69.999
- **THEN** 报告 `LOW_SCORE`，保留 69.999 和 70，不进入特征提取或推理，不产生成功文件与指标

#### Scenario: 评分达到阈值
- **WHEN** 实际评分为 70 且其他执行条件满足
- **THEN** 允许进入特征计算，后续失败仍不能保存成功结果

#### Scenario: 评分无效
- **WHEN** 评分为空、含非有限值或评分器发生意外异常
- **THEN** 按执行或契约错误终止，不伪造评分或质量结论

### Requirement: 糖尿病风险 v1 先验证原始概率再执行三分类
糖尿病风险 v1 MUST 为单个任务提取恰好一个有限且位于 `[0, 1]` 的原始目标类别概率 `prob`。空输出、错误形状、数量不匹配、非有限或越界概率 MUST 以 `RESULT.INVALID_OUTPUT` 终止，不限幅或补值。合法概率 MUST 原精度保留；分类使用与 ECMAScript `Number(prob.toFixed(2))` 相同的值 `p`，`p < 0.66` 为整数 0（低风险），`0.66 ≤ p < 0.76` 为整数 1（中风险），`p ≥ 0.76` 为整数 2（高风险），字段名为 `risk_level`。

#### Scenario: 返回概率与三分类
- **WHEN** 原始概率为 0.2、0.72381、0.9
- **THEN** `prob` 分别原样保留，`risk_level` 分别为 0、1、2

#### Scenario: 舍入后跨越分类边界
- **WHEN** 原始概率依次为 0.654、0.655、0.659、0.754、0.755、0.759
- **THEN** 分类分别为 0、1、1、1、2、2，原始概率不被舍入值覆盖，也不直接按原始概率比较阈值

#### Scenario: 概率与分类端点
- **WHEN** 原始概率依次为 0、0.66、0.76、1
- **THEN** 分类分别为 0、1、2、2；分类字段必须是整数而非布尔值或字符串

#### Scenario: 无效概率不得被分类掩盖
- **WHEN** 原始概率为 NaN、正负无穷、负数或大于 1，或预测结构不符合单任务概率输出契约
- **THEN** 整个结果拒绝，不产生概率投影、风险分类或成功输出

### Requirement: 糖尿病风险 v1 返回一致结果与受保护波形
糖尿病风险 v1 成功结果 MUST 同时包含未舍入 `prob`、`risk_level` 和实际质量信息。可投影概率代码 MUST 为 `diabetes_probability`，类型为 number，单位为 `ratio`，数值与 `prob` 一致；分类保留在完整结果中。成功执行 MUST 输出逻辑名 `processed_ppg` 的 CSV，保留毫秒时间轴与对应处理后信号，文件仅通过既有受保护下载提供，不暴露本地绝对路径。结果 MUST NOT 被表达为血糖浓度或确诊结论。

#### Scenario: 查询与下载成功结果
- **WHEN** 任务成功且版本选择投影 `diabetes_probability`
- **THEN** 任务详情同时提供概率、分类与质量信息，指标等于未舍入概率，所有者可下载与该任务对应的处理后 PPG

#### Scenario: 拒绝越权访问波形
- **WHEN** 其他用户或不匹配渠道请求输出文件
- **THEN** 沿用任务所有权与渠道检查拒绝访问，不因新增算法公开健康数据

#### Scenario: 版本与相邻任务隔离
- **WHEN** 不同输入任务交错使用两个模型发布版本，渠道在执行期间切换版本
- **THEN** 每个任务使用自身冻结版本，概率、分类、质量和文件均属于本次调用，不继承其他任务状态

### Requirement: 血压 v1 接受 PPG 与加速度离线输入
正式算法 `ppg_acc.active.offline.bp.v1` MUST 要求 `ppg`、`acc` 两个 CSV，不要求 frame 文件或客户端元数据。PPG MUST 使用毫秒 `timestampFrame` 和恰好一组完整 RGB 或 YUV 通道，每帧单行，可选 blockIndex 仅为整数 0。ACC MUST 包含毫秒 `timestampEvent` 及 accX、accY、accZ。必需数值 MUST 有限，各时间轴 MUST 严格递增且满足执行所需数据长度与采样率；无效输入 MUST 明确失败，不排序、选块、插值或补齐。

#### Scenario: 使用现有双传感器采集文件
- **WHEN** 合法单块 PPG 和 ACC 文件满足执行条件，没有 frame 文件和客户端元数据
- **THEN** 血压算法允许执行，不额外要求其他传感器文件

#### Scenario: 拒绝多块或损坏输入
- **WHEN** PPG 同帧多行、blockIndex 非整数 0、通道组不完整，或任一路必需数值非有限、时间轴不递增、采样率或数据长度不支持处理
- **THEN** 算法报告 `INFERENCE.INVALID_INPUT` 及明确受控原因，不生成默认血压或质量结论

### Requirement: 血压 v1 固定双模型与归一化制品
血压 v1 MUST 绑定 `sbp`、`dbp`、`normalize` 三个固定版本制品，后缀分别为 joblib、joblib、csv，拒绝非空参数。两个模型 MUST 各接受六维特征，归一化参数 MUST 提供 X1、age、pr、bmi、height 的有限均值与有限非零标准差。不兼容资源 MUST 按制品错误失败，不扫描 latest 或使用默认权重。可执行对象制品 MUST 通过受信发布流程提供；系统 MUST NOT 将后缀检查宣称为安全反序列化。

#### Scenario: 缺失或不兼容制品
- **WHEN** 版本缺少任一制品，归一化参数缺列、标准差为零，或模型不支持六维特征
- **THEN** 系统拒绝发布配置或在实际加载时报告 `INFERENCE.INVALID_ARTIFACT`，不选择其他版本资源替代

#### Scenario: 固定计算规则不可由参数覆盖
- **WHEN** 版本提供阈值、滤波、峰配对或其他非空参数
- **THEN** 配置被拒绝，不覆盖血压 v1 的固定解释

### Requirement: 血压 v1 使用冻结资料并保留旧版缺失解释
血压 v1 MUST 只从任务提交快照读取 age_years、height_cm、weight_kg、gender，映射到旧版年龄、厘米身高、千克体重和 sex。年龄、身高、体重缺失 MUST 保留旧版零值路径，不能设为通用必需资料而提前拒绝。常规快照 gender 的 0、1、2 MUST 原样用于 sex，不新增编码或按后续资料更新重算。

#### Scenario: 缺失数值资料仍进入旧计算路径
- **WHEN** 已冻结资料中的年龄、身高或体重为空，gender 为 0
- **THEN** 对应数值资料按旧规则补零，sex 保留 0，执行不因缺少这些资料被通用必需资料检查拒绝

#### Scenario: 提交后更新资料
- **WHEN** 用户在提交后修改生日、身高、体重或性别
- **THEN** 已提交任务继续使用原快照，不读取修改后的资料

### Requirement: 血压 v1 保留旧版 PPG 质量门禁
血压 v1 MUST 对旧规则清洗后的 PPG 计算实际质量分数，使用固定阈值 70。分数严格低于 70 时 MUST 报告 LOW_SCORE 和实际比较值，停止后续 AO 特征与血压预测；分数等于阈值允许继续。算法 MUST NOT 新增 SCG 质量门禁，亦不得将非法评分或意外异常补为默认分数或质量结论。

#### Scenario: 质量门槛两侧
- **WHEN** 实际 PPG 分数分别为 69.999 和 70
- **THEN** 前者低分终止并保留实际比较值，后者可进入后续计算，但不保证最终成功

#### Scenario: 非法评分不代表质量拒绝
- **WHEN** 质量计算得到 NaN、无穷或抛出未预期异常
- **THEN** 按执行或契约错误失败，不伪造质量通过、低分或无可用信号结论

### Requirement: 血压 v1 保留旧版信号与特征解释
血压 v1 MUST 固定旧版 PPG 转换与清洗、基于负 accZ 的 SCG 清洗、AO 重建、峰检测及原始毫秒时标配对。配对 MUST 在 PPG 峰前 50–500 ms 内取最近 AO；PTT MUST 保留旧严格 IQR 筛选、绝对均值与六位小数规则，PR 保留旧时长取整及整数化规则。模型特征 MUST 按 PTT秒、年龄、PR、BMI、身高米、sex 排列，前五项按版本归一化，sex 原样保留，不新增重采样、时钟校准或训练。

#### Scenario: 新旧数值对照
- **WHEN** 新旧计算链使用同一合法文件、资料、配套制品和可核验环境，得到有效有限结果
- **THEN** 清洗波形、质量分数、PTT、PR、六维特征和两个预测在明确记录并解释的浮点容差内一致，分支和整数规则一致

#### Scenario: 两路起点不同
- **WHEN** PPG 与 ACC 使用同一时标但起始时间不同
- **THEN** 算法保留原始时间差配对，不分别归零或自动平移对齐

### Requirement: 血压 v1 保留旧版零值回退并区分非法计算
血压 v1 MUST 保留旧 AO 重建的频率条件回退和无选中模态时的零信号行为；无有效 AO/PPG 配对返回空 PTT 时 MUST 将 PTT 置为 0 后继续旧特征和双模型预测，不新增拒绝。IQR 筛选清空得到的 NaN MUST NOT 被当作无配对补零；非法中间值导致执行失败或非法预测时 MUST 终止，不能伪造成功血压。

#### Scenario: 无有效配对仍预测
- **WHEN** 合法数据经旧规则处理后没有有效 AO/PPG 配对，其他条件允许执行
- **THEN** PTT 按旧规则取 0，继续形成六维特征和双模型预测，不仅因无配对报告质量拒绝

#### Scenario: 无可选 AO 模态
- **WHEN** 旧双条件选择及频率回退均未选中模态
- **THEN** 使用旧零重建信号继续后续路径，不引入新的 SCG 拒绝规则

#### Scenario: 相等 PTT 被严格筛选清空
- **WHEN** 已有配对的 PTT 全部相等，使旧严格 IQR 边界筛选结果为空
- **THEN** 保留该计算的非法值语义，不补零、不放宽边界；后续若报错或产生非有限预测则失败而非保存成功结果

### Requirement: 血压 v1 输出有限且一致的双血压结果
血压 v1 MUST 分别得到一个有限 sbp 和 dbp，完整结果与对应投影值 MUST 一致，指标类型为 number、单位为 mmHg，正式身份为 isExample=false。算法 MUST 保留原预测，不新增限幅、默认值或四舍五入。任一预测缺失、形状不支持或非有限 MUST 报告 RESULT.INVALID_OUTPUT，不能保存单项成功或医学有效性声明。

#### Scenario: 合法预测不被医学范围修正
- **WHEN** 两个模型分别返回有限预测 145.6789 和 92.3456
- **THEN** 完整结果和 sbp/dbp 指标保持对应原值，不限幅或四舍五入，并携带实际 PPG 质量信息

#### Scenario: 单项非法导致整次结果失败
- **WHEN** 任一模型返回空预测、不支持的预测形状、NaN 或无穷，即使另一项预测有限
- **THEN** 本次以 RESULT.INVALID_OUTPUT 失败，不保存部分成功指标或补默认血压

### Requirement: 血压 v1 输出受保护且任务隔离的处理波形
血压 v1 成功执行 MUST 返回 processed_ppg 和 processed_scg CSV，分别包含 timestamp/ppg 与 timestamp/scgX/scgY/scgZ；SCG 的 X/Y 为零、Z 为旧重建波形，时间轴与实际输出长度一致。文件 MUST 写入当前执行目录并以受保护逻辑引用返回。版本资源 MAY 复用，但任务波形、资料、质量、预测和路径 MUST 隔离，失败不得登记成功输出。

#### Scenario: 成功文件可核对
- **WHEN** 正式血压任务成功完成
- **THEN** 所有者可下载两份与本次计算对应的 CSV，包含毫秒时间轴，不暴露服务器路径

#### Scenario: 相邻任务和版本隔离
- **WHEN** 不同输入、资料或版本的任务交错执行
- **THEN** 每个任务使用自身冻结资料、版本模型和输出目录，不继承其他任务的波形、质量或结果

#### Scenario: 拒绝越权和失败结果下载
- **WHEN** 非所有者、不匹配渠道请求输出，或任务未成功登记该输出
- **THEN** 按既有访问规则拒绝，不因新增血压算法开放文件访问

### Requirement: 统一离线场景具有固定成员与明确身份
系统 MUST 提供 `统一PPG场景` 的 `ppg.active.offline.all.v2`，固定按 `hr`（`ppg.active.offline.hr.v1`）→`br`（`ppg.active.offline.br.v1`）→`spo2`（`ppg.active.offline.spo2.v1`）→`diabetes`（`ppg.active.offline.diabetes.v1`）执行；`统一PPG+ACC场景` 仍为 `ppg_acc.active.offline.all.v1`，仅含 `bp`（`ppg_acc.active.offline.bp.v1`）。两者 MUST 非示例，不自动扩充成员。旧融合 `ppg.active.offline.hr_br.v1` 与旧 `ppg.active.offline.all.v1` MUST 退役，不保留兼容别名；归档材料不变。

#### Scenario: PPG 场景执行全部固定成员
- **WHEN** 合法 PPG 场景任务执行并完成汇总
- **THEN** 结果恰好包含 hr、br、spo2、diabetes 四项，不要求客户端指定成员或逐项建任务

#### Scenario: PPG ACC 场景只测血压
- **WHEN** 合法 PPG ACC 场景任务执行并完成汇总
- **THEN** 结果恰好包含 bp，不额外执行 HR/BR、血氧或糖尿病风险

#### Scenario: 新算法不会自动进入旧场景
- **WHEN** 系统增加其他独立算法或成员的新实现修订
- **THEN** PPG all.v2 与 PPG+ACC all.v1 继续使用固定成员与实现，不自动改组合

### Requirement: 场景输入和资源固定于一个发布版本
PPG 场景 MUST 要求 `ppg` CSV 及 `spo2`、`feature_names`、`stable_features`、`diabetes` 制品；PPG ACC 场景 MUST 要求 `ppg`、`acc` CSV 及 `sbp`、`dbp`、`normalize` 制品。制品格式 MUST 沿用对应成员规则，发布时集合完整且文件存在。两个场景 MUST 拒绝非空参数，不要求额外必需资料或客户端元数据；成员只能读取同一次任务的原始文件、冻结快照及场景版本制品，不读取其他模型的渠道当前选择。

#### Scenario: 一次上传供多个成员读取
- **WHEN** 用户为 PPG 场景上传一份原始 PPG 并提交
- **THEN** 四成员使用同一份原始输入，不要求副本，不把处理后单通道信号作为其他成员输入

#### Scenario: 版本切换不改变已提交场景
- **WHEN** 场景提交后渠道切换场景版本或独立算法版本
- **THEN** 已提交任务继续使用原场景版本的制品及固定成员实现，不混用其他发布版本

#### Scenario: 发布配置缺少资源
- **WHEN** 待发布场景版本缺少必需制品、物理文件不存在或提供额外制品及非空参数
- **THEN** 发布被拒绝，不以运行时部分成功能力放宽发布完整性要求

#### Scenario: 不提升所有成员的输入门槛
- **WHEN** 原始 PPG 可以被读取，但仅满足部分成员的数据长度或采样条件
- **THEN** 各成员按自身规则成功或失败，场景不因某成员需要更长输入而提前拒绝其余成员，也不补帧、插值或重采样满足门槛

### Requirement: 成员错误只终止对应成员
场景 MUST 隔离成员资源加载、输入校验、质量拒绝、执行异常和结果错误，将其记录为该成员失败并继续其他成员；不可用制品不得自动替换为其他版本。成员调用内部的原子成功规则 MUST 保持，失败成员不返回部分指标或成功文件。场景 MUST NOT 吞掉进程终止或整体硬超时，也不得把无法完成汇总的场景错误伪装成全部成员已完成。

#### Scenario: 制品不兼容仍保留其他成功
- **WHEN** 糖尿病模型无法加载或维度不匹配，而独立 HR、BR 与血氧正常
- **THEN** diabetes 记录 INFERENCE.INVALID_ARTIFACT，其他成功成员的完整结果、指标与文件仍被保留

#### Scenario: 发布后成员文件缺失
- **WHEN** 已发布场景的 diabetes 制品在实际使用前缺失，其他资源与原始输入仍可用
- **THEN** diabetes 制品失败，HR、BR 与血氧仍可执行，场景不回退其他制品

#### Scenario: 中间成员意外异常不阻止后续成员
- **WHEN** HR、BR 已成功，血氧抛出普通未预期异常，糖尿病尚未执行
- **THEN** spo2 记录安全执行失败，diabetes 仍执行；异常正文不进入汇总

#### Scenario: BR 失败不影响成功 HR
- **WHEN** hr 成员产出有限 HR，而 br 成员产出 NaN
- **THEN** hr 为 SUCCEEDED 并保留自身结果、指标、文件；br 为 FAILED/result=null，不造数，其他成员继续

### Requirement: 场景返回固定分组结果与测量结局
完整计算载荷 MUST 恰含 `outcome/results`，results 包含所有固定成员，每项恰含 `algorithmKey/status/result/failureCode/failureMessage/qualityFailure`。status MUST 仅为 SUCCEEDED 或 FAILED；成功保留独立算法载荷，失败字段为空；失败 result=null，仅有安全失败字段。PPG v2 MUST 按四成员成功数判定：4 为 ALL_SUCCEEDED，1–3 为 PARTIALLY_SUCCEEDED，0 为 ALL_FAILED，不允许沿用三成员计数或返回处理中成员、跨算法总质量。HR、BR 读数路径 MUST 分别为 `results.hr.result.hr/results.br.result.br`。

#### Scenario: 混合成功失败的完整汇总
- **WHEN** HR、BR、血氧成功，糖尿病质量拒绝
- **THEN** outcome 为 PARTIALLY_SUCCEEDED，四项均存在，前三项保留自身载荷，diabetes 的 result=null 且只有安全失败信息

#### Scenario: 所有成员失败仍有可解释结果
- **WHEN** 所有固定成员都完成调用但均失败
- **THEN** outcome 为 ALL_FAILED，每项保留自身失败信息，不以空对象、默认指标或场景级 quality 代替

#### Scenario: 单成员场景的结局
- **WHEN** PPG ACC 场景的 bp 分别成功或失败且汇总正常完成
- **THEN** outcome 分别为 ALL_SUCCEEDED 或 ALL_FAILED，不产生 PARTIALLY_SUCCEEDED

### Requirement: 场景指标与成功成员严格一致
场景 MUST 只合并成功成员的原指标代码、类型、单位和数值：PPG 为 hr、br、spo2、diabetes_probability，PPG ACC 为 sbp、dbp。失败成员不产生指标行或默认值，risk_level 仍只在糖尿病完整结果中。场景 MUST 校验成员集合、实现标识、成功载荷、失败字段、outcome、指标及文件相互一致；伪造或损坏的最终汇总不得被保存为成功结果。

#### Scenario: 只投影成功成员
- **WHEN** HR、BR 与血氧成功，diabetes 失败，版本选中全部四指标
- **THEN** 只保存 hr、br、spo2，数值等于各成功载荷中的原值，不创建 diabetes_probability 或 risk_level 投影

#### Scenario: 全部失败没有指标
- **WHEN** 场景正常完成并产生 ALL_FAILED
- **THEN** 指标集合为空，所有成员失败仍作为权威完整结果保留

#### Scenario: 汇总被错误修改
- **WHEN** 成员成功状态与载荷不匹配、成员缺失、algorithmKey 不匹配、outcome 不符或指标与成功载荷不一致
- **THEN** 最终汇总以 RESULT.INVALID_OUTPUT 拒绝，不部分保存该损坏汇总


### Requirement: RPPG 双来源算法具有独立稳定身份

系统 MUST 注册 `rppg.active.offline.hr.v1` 与 `rppg.passive.offline.hr.v1`，分别只接受 active 与 passive 会话，均为 `isExample=false`。两者 MUST 要求逻辑输入 session、pulse、hr、beat，允许后缀分别为 json、csv、csv、csv；无需模型制品或必需健康资料，只接受空参数。输出指标 MUST 为 hr/number/beats_per_minute，正式身份不代表医学认证。

#### Scenario: 无制品版本可发布执行
- **WHEN** 两个算法分别绑定空参数、零制品且具有合法四文件输入的发布版本
- **THEN** 可以沿用现有模型和任务流程执行，不要求额外文件、评分、资料或占位制品

#### Scenario: 来源或参数不符合定义
- **WHEN** 主动算法收到 passive 会话、无扰算法收到 active 会话，或版本含非空参数
- **THEN** 明确拒绝，不自动切换算法、不改写来源或使用参数放宽固定规则

### Requirement: RPPG 接收定稿 v2 四文件

RPPG MUST 校验 session.json 为 `schemaVersion=rppg-session-v2` 且 `complete=true` 的对象，包含合法会话身份、来源、原生算法版本、UTC 起止时间、冻结 config、cameraSummary、termination、signalStatus、sampleCounts 和 segmentRanges。其余三文件 MUST 符合各自固定 CSV 表头及记录类型。旧 v1 三文件、未定稿元信息、缺失文件或损坏结构 MUST 以受控输入失败终止，不补造或转换。

#### Scenario: 读取当前原生四文件
- **WHEN** 提供的 pulse 表头为 `segmentIndex,sampleIndex,timeMs,value`，hr 表头为 `segmentIndex,windowStartNs,windowEndNs,heartRateBpm,valid,reason,spectralSnrDb`，beat 表头为 `segmentIndex,previousPeakTimestampNs,peakTimestampNs,intervalNs,heartRateBpm`，元信息与各记录合法
- **THEN** 服务端按原格式完整读取，不重写列名、单位、片段和时间轴

#### Scenario: 合法空逐搏或空信号文件
- **WHEN** beat 只有表头，或合法无信号会话的三个 CSV 均只有表头且元信息计数、范围及结论一致
- **THEN** 文件结构校验通过，是否产生心率由有效频谱窗口决定，不因文件只有表头便将其认定为损坏

#### Scenario: 输入版本或结构不合法
- **WHEN** 缺少 beat、schema 为 v1、complete 不为布尔 true、必需字段类型错误、CSV 表头不符或记录损坏
- **THEN** 任务以 `INFERENCE.INVALID_INPUT` 失败，不自动补文件或把技术损坏解释为 NO_VALID_SIGNAL

### Requirement: RPPG 精确保留时间并验证记录自洽

RPPG MUST 用整数解释绝对纳秒及 RR 间隔，精确解释 pulse 相对毫秒并与传感器原点、片段范围核对，不先将绝对纳秒转为浮点。索引及计数 MUST 为合法非负整数，必需数值 MUST 有限且不得接受布尔值冒充数值。窗口身份、文件计数、片段范围、信号结论和逐搏峰间隔 MUST 与实际记录一致；不排序修复、拼接片段、插值或重复计数。

#### Scenario: 大纳秒时间保持精度
- **WHEN** 绝对纳秒超过通用浮点精确整数范围，pulse 相对毫秒具有小数部分
- **THEN** 窗口和峰顺序、间隔及 segmentRanges 的核对仍使用精确时间，不因浮点舍入丢失不同时间身份

#### Scenario: 重复窗口与元信息冲突
- **WHEN** 出现相同 segmentIndex、windowStartNs、windowEndNs 的两条窗口，或 sampleCounts、segmentRanges、signalStatus 与文件不一致
- **THEN** 以输入失败拒绝，不静默去重后成功、不改变平均数或篡改元信息

#### Scenario: 逐搏关系损坏
- **WHEN** 峰时间逆序、间隔非正、peakTimestampNs 减 previousPeakTimestampNs 不等于 intervalNs，或记录引用非法片段
- **THEN** 输入失败，即使 hr 文件另有有效窗口也不保存成功结果

#### Scenario: CSV 原因包含转义文本
- **WHEN** 合法拒绝原因含按标准 CSV 规则引用的逗号、双引号或换行
- **THEN** 按一个字段读取，不错列、不截断记录，不将合法文件当作损坏

### Requirement: RPPG 心率只汇总有效频谱窗口

RPPG MUST 仅使用完整 hr.csv 中 valid=true 且具有有限正 heartRateBpm 的唯一窗口计算等权算术平均。valid MUST 只接受原生 true/false；无效窗心率为空，非空 SNR 必须有限。服务端 MUST 保留结果精度，不按长度、SNR 或片段加权，不限幅或舍入，不重算有效性，也不将逐搏、波形或其他会话读数加入均值。

#### Scenario: 只计算本轮有效窗口
- **WHEN** 有效窗口心率为 70、80、90，另有无效窗口和任意合法逐搏序列
- **THEN** hr 为 80，validWindowCount 为 3，逐搏值、无效窗口及片段归属不改变均值

#### Scenario: 有效性与数值冲突
- **WHEN** valid=true 的心率为空、非正或非有限，valid=false 的心率却非空，或 valid 是其他文本
- **THEN** 输入失败，不跳过坏记录后产出看似合法的均值

#### Scenario: 不引入新的质量门槛
- **WHEN** 输入在自身冻结配置下包含合法有效窗口，配置版本或窗口长度不同于当前手机默认值
- **THEN** 使用文件已确认的有效性，不按服务端默认 SNR、百分制评分、最短目标时长或当前配置重新拒绝窗口

### Requirement: RPPG 合法无有效心率使用无评分拒绝

完整且自洽的 RPPG 会话没有有效频谱窗口时 MUST 以 `INFERENCE.QUALITY_REJECTED` 和 `NO_VALID_SIGNAL/details=null` 结束，不输出成功心率、指标或文件。已有合法逐搏不能替代频谱心率。输入损坏 MUST 先按输入失败处理，不生成虚构评分、阈值、零心率或沿用旧值。

#### Scenario: 正常完成但没有有效窗口
- **WHEN** 四文件合法、会话正常完成且没有有效频谱窗口
- **THEN** 任务 FAILED、result=null，公开 NO_VALID_SIGNAL 且 details=null，不产生 hr 指标，已上传四文件仍保留

#### Scenario: 只有逐搏结果
- **WHEN** 有合法逐搏记录但所有频谱窗口无效
- **THEN** 仍为无有效信号拒绝，不计算逐搏均值替代最终心率

### Requirement: RPPG 成功结果固定且与指标一致

RPPG 成功载荷 MUST 恰含 hr、sessionId、source、validWindowCount、algorithmVersion、configVersion、termination、signalStatus；均值有限且为正、有效窗数量为正整数、signalStatus 为 valid_heart_rate，身份及结束原因符合本算法输入合同。指标 MUST 恰为与载荷同值的 hr；不产生重复的波形输出文件、百分制 quality、额外结果摘要或内部诊断。

#### Scenario: 保存可追溯结果且无文件副本
- **WHEN** 正常完成的 RPPG 存在合法有效频谱窗口且结果校验通过
- **THEN** 现有成功事务保存完整权威载荷、SUCCEEDED 和版本选中的 hr 投影；载荷保留手机算法及配置版本，输出文件集合为空，原四文件仍走输入下载接口

#### Scenario: 伪造或损坏输出被拒绝
- **WHEN** 输出来源与固定算法不符、有效窗数量为零、指标与 hr 不一致、字段缺失或出现伪造 quality
- **THEN** 以 `RESULT.INVALID_OUTPUT` 拒绝，不部分保存成功状态、健康读数或投影

