## MODIFIED Requirements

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

## ADDED Requirements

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
