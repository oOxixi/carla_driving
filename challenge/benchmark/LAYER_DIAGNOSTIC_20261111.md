# Teacher → Student Head → Adapter → 执行：统一口径诊断

完成日期：2026-11-11；证据整理于2026-11-10启动。只读旁路分析，不是新的模型成绩或正式Gate。

## 结论

当前这850例中，主要离散动作并没有在原始Head阶段大面积丢失；明显差异集中在速度回归、
Adapter字段处理及比较口径。不能根据83场闭环的63场通过，直接断言23M模型容量不足。
但这850例都是已观察的历史验证数据，也不能用其高匹配率证明未知任务泛化已解决。

本次没有更改权重、训练、原标签、原评分、原始报告或安全限制。仅新增诊断工具及测试。

## 1. 固定了什么

- GitHub证据提交：`2da949be62eccade91e62dc081e5776e652e485a`。
- 历史回放：2026-10-09的FP32与Full INT8两次CPU离线回放；每次850例，六个cohort。
- FP32 ONNX SHA256：`681a5d4bf16ba61741ef0e559649c43c041de649eef3e8e6f0b6285beaab4286`。
- INT8 ONNX SHA256：`275dce5c426fff85a0375eb286fc67febac8d835c1e36fe15b0fbd707cf836c3`。
- 核验manifest绑定的raw_outputs、Student预测、Teacher参考预测的完整SHA256。
- 核验两次回放除模型以外的来源绑定相同，逐例核验cohort、case、sample、request、command及RGB摘要。
- 仓库当前同名cases文件不总是原始字节；本机保留的冻结快照通过原manifest精确SHA256后才允许使用，
  不按文件名或“内容看起来差不多”替换。原始Head词表来自同样哈希绑定的contract源码。

限制：模型二进制、原RGB字节本次没有重新加载或重哈希，模型身份取自回放manifest；
没有逐例保存的实际输入张量哈希，因此本次证明来源快照一致，不能补签历史实际feed的位级一致性。
Teacher为已存参考，不是重新推理或独立人工真值；其自身匹配率100%不是正确率证明。

## 2. 新口径

只比较计划步数以及五个字段：behavior、target_id、target_lane、completion.type、target_speed_mps。
不是全量ManeuverPlan等价，未把precondition、timeout等其他字段自动算成匹配。

- Head：未加动作掩码的原始argmax；pointer按同一输入的前8个目标解码，NONE按训练编码映射为null。
- Adapter：该次回放实际保存的解码计划，不重新用今天的Adapter生成答案。
- speed：沿用训练监督含义，Teacher为null时不要求数值；Teacher给出数值但Student缺值则失败。
  数值容差固定0.5 m/s。缺步、额外步骤和预测失败保留分母。
- “首次观察到差异”不等于“这一层存在bug”：安全过滤、表示口径和字段约束可能是有意设计。
  不根据模型输出反改Teacher标签，不把安全收紧强行改成不安全动作以追分。

## 3. 850例逐层结果

分母为850个case，不是931个步骤，也不与历史按step计的99.57%混用。

| 按case统计 | FP32 Head | FP32 Adapter | INT8 Head | INT8 Adapter |
| --- | ---: | ---: | ---: | ---: |
| 步数匹配 | 849 | 849 | 849 | 849 |
| 动作序列匹配 | 849 | 845 | 849 | 845 |
| 目标ID匹配 | 849 | 825 | 849 | 825 |
| 目标车道匹配 | 847 | 847 | 847 | 847 |
| 完成类型匹配 | 849 | 847 | 849 | 847 |
| 上述离散项联合匹配 | 847 | 821 | 847 | 821 |
| 速度项匹配，缺值失败 | 605 | 209 | 590 | 192 |

FP32的首次可观察差异：245例Head已不同且Adapter未恢复；396例Head所选字段匹配但Adapter后不同；
209例所选字段均匹配。396例不是396个已证实的Adapter错误，大量差异是速度字段被置null。

## 4. 已定位的具体问题

### A. 24步YIELD的目标在Adapter处丢失

这24步的原始pointer均已匹配Teacher，Adapter输出的target_id却全部变为null。
源码 `_POINTER_GROUNDED_BEHAVIORS` 仅包含FOLLOW、AVOID_OBSTACLE、SLOW_DOWN，没有YIELD。

例：`TC_E01_yield_pedestrian_resume#0016`：

- 原句：前方行人准备横穿，请提前礼让行人。
- Teacher与Head：YIELD，目标C-0010。
- Adapter：YIELD，目标null。

这是明确的目标信息丢失位置；是否直接造成某次闭环失败，还需同次执行trace证明。
下一步应核对YIELD目标合同及下游消费者，再决定如何保留目标，不盲目扩展所有行为的pointer范围。

### B. 速度差距必须拆为“回归误差”和“字段不输出”

Teacher共931步提供数值速度；Adapter仅370步仍有数值，561步变成null：

- 135步为STOP/PULL_OVER的零速度表示差异；
- 24步为YIELD的零速度；
- 402步是Teacher有正速度、Adapter无速度，包括KEEP_LANE、TURN、AVOID、RETURN及换道。

`_step`只给SET_SPEED、SLOW_DOWN、FOLLOW输出target_speed。
其余行为可能依赖执行层继承速度，不能把402步全部断言为车辆未达到目标；
但当前Teacher监督、Adapter输出及评分显然没有统一速度字段的适用范围。
也不能把全部缺值宽松判成正确，掩盖真正丢失的速度任务。

### C. 旧速度MAE有缺值分母漏洞

旧 `teacher_student_decay.py` 累加双方都有数值时的误差，但除以Teacher给数值的全部步骤，
等效地让缺失Student预测贡献零误差。

在本次FP32数据中：误差和210.580410，实际双方有数值370步，Teacher有数值931步。

- 旧公式：210.580410 / 931 = **0.226187 m/s**；
- 有效数值预测的MAE：210.580410 / 370 = **0.569136 m/s**；
- 缺失数：**561/931**，必须另列；
- 含缺值失败的±0.5 m/s命中：**209/931**。

新报告同时保留有效预测MAE、覆盖率及缺值失败的命中分母，没有覆盖旧报告或修改官方scorer。
0.569136也不能当作全931步的总体误差；不存在合理的“缺失预测误差自动等于0”。

### D. 组合任务的输入合同也要检查，不应只追模型

`QWF_02_lane_change_then_speed#0368`要求“确认安全后向左变道并保持二十公里每小时”。
Head给出CHANGE_LANE_LEFT→SET_SPEED；该参考Teacher仅有一个换道步骤。
请求allowed_behaviors只有STOP和CHANGE_LANE，Adapter将第二步改成STOP。

这是一个需复核的“原句—Teacher标签—请求动作集合”冲突候选，不是证明模型两步必然正确。
不能按Teacher自身100%就跳过原句任务完整性，也不能直接扩大安全允许集合。

## 5. 量化新增了什么

FP32→INT8：动作、目标、车道、完成类型、步数的匹配没有新增退化。
速度容差下有37例由匹配变不匹配、20例由不匹配变匹配，净减少17例。
双方有数值的370步MAE：0.569136 → 0.616732 m/s。

说明速度量化误差值得优化，但它不能解释FP32就存在的字段删除和执行失败。
当前不应优先堆叠SmoothQuant/AWQ/GPTQ或直接加大Student，先统一速度与目标合同。

## 6. 83场执行结果为什么还不能全部归因

FP32与INT8各83场、各63场通过，保留20场失败检查键。
症状包括速度窗口、目标绑定、路线完成、故障响应、安全接管事件和命令顺序。

这83场运行与850例离线回放不是同一批请求；现有83场摘要没有完整的同次Head→Adapter→FSM trace。
不能仅凭scenario名称相同，把某条离线差异强行连接到某次场景失败。
本轮执行层统一标为 `EVIDENCE_GAP`，没有编造“20场失败已全部定位”。

下一次只选失败目标段补证，不必重跑所有场景：

1. 固定同一候选、场景和seed，记录run_id、request_id、frame_id、四路输入张量摘要；
2. 同次保存Teacher参考来源、原始十头输出、Adapter计划、FSM应用/拒绝原因、安全覆盖和执行终态；
3. 先验证静态障碍目标绑定、设速20km/h、组合命令派发三类问题；
4. 只修复被完整链路证实的通用问题，再对比FP32/INT8。保留所有安全门禁及原始失败。

## 7. 测试、产物及复现

- 新工具测试：**13 passed**。
- 整个 `challenge/benchmark/tests`：**207 passed、3 failed**。
  三项失败定位到两个冻结policy JSON在Windows工作树被转成CRLF；Git原始对象为LF，
  将本机字节规范化为LF后与Git完全一致。没有改policy、重签哈希或跳过测试，不声称全量通过。
- 输出/实现哈希核验：PASS。
- 语义LoRA工作区、main、生产服务、模型和7B方案未改动。未提交或推送GitHub。

最新产物：`artifacts/layer_diagnostic_20261110_03/`。
`_01`、`_02`为本轮中间分析，保留而不覆盖。

- `report.json`：统一定义、身份、分母、分层指标、量化增损ID及执行证据缺口。
- `fp32_layers.jsonl` / `full_int8_layers.jsonl`：逐例参考、Head投影、Adapter投影、差异、请求上下文。
- `quantization_changes.jsonl`：量化后数值投影变化，不能将浮点微差自动计成行为退化。
- `artifact_manifest.json`：输入Git blob或本机精确匹配快照及全部输出SHA256。

```powershell
python -m pytest -q challenge/benchmark/tests/test_layer_diagnostic.py
python -m challenge.benchmark.layer_diagnostic `
  --evidence-commit 2da949be62eccade91e62dc081e5776e652e485a `
  --output artifacts/<new-diagnostic-directory>
```

复算拒绝复用已有输出目录、身份/哈希错位、重复ID、不同case覆盖、词表形状变化和无效Head值。
当前复现仍依赖本机保留的7项精确字节快照；干净检出若缺少原manifest绑定的来源，会失败关闭，
不能用当前同名文件代替。下一步归档/转交应连同这些快照及原始回放文件，不只发送脚本。
