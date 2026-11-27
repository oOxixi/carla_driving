# 合同缺陷修复及定点复测

日期：2026-11-11。接续 `LIVE_CONTRACT_TRACE_20261111.md`，只修改已定位的Adapter字段合同和离线速度指标；没有修改权重、输入形状、场景或安全门禁。未推送GitHub。

## 已修改

1. **普通左右换道保留模型速度。** `student_adapter.py` 原先将换道 Head 的速度无条件置null，执行器因此继承到等待STOP/初始零速。现在保留经现有 `_bounded_speed` 限制后的预测值，仍经过 PlanValidator 和 PlanCompiler；零预测仍为零，不凭空提高。没有从后续SET_SPEED步骤借速度，也不直接采用命令hint替换模型。
2. **YIELD不丢弃有效目标。** 模型选中当前请求中的目标时保留它；选择NONE仍为null，不强制猜最近目标。YIELD以0 m/s作为保守停止让行速度，补齐下游 `control_command_to_voice_envelope` 必须提供速度的执行合同。没有将目标改成场景真值、强制所有YIELD有目标，或缩短危险保持窗口。
3. **离线速度统计修正。** `teacher_student_decay.py` 的MAE只除以有效数值配对数，另列覆盖率、缺失数和有效配对数；缺失步骤仍计入Teacher速度任务分母。NaN/Inf/布尔预测不能冒充数值。跨cohort最大误差取max而非求和，精确零误差保留0而非null。输出标记 `metrics_version=2.0`，旧报告不覆盖；这不是重新签发正式Gate。

这不是“模型突然更准了”：第1、2项恢复或补齐执行合同，第3项修正计量。设速Head的真实偏差仍保留。

## 验证

- 服务器：A1完整测试、Canonical桥接、CARLA helper、ManeuverFSM、Student服务、速度统计，共 **230 passed**。
- 本机：追踪、关联及既有逐层诊断，共 **21 passed**；`git diff --check` 通过。
- 新回归包括：左右换道、低速上限、零预测、不安全间隙等待、两步计划仅应用首步速度、YIELD有/无目标、YIELD到执行Envelope、显式速度hint不覆盖预测、缺速度/缺步骤/非有限值/跨cohort最大误差。
- 对前次三条真实请求做**同一原始Head的Adapter A/B**：设速和STOP计划完全不变；组合任务仅首步 `target_speed_mps: null → 5.245570659637451`。这是同Head解码比较，不是重新推理成绩。

## 实际闭环观察

仍使用原robust-v3权重和前次诊断FP32 ONNX，Town03_Opt，真实sensors/perception。隔离快照运行提交为 `92a0fe3`；后续补充的测试与离线指标代码不参与已启动的CARLA执行。生产18005服务未替换。

三场复测已结束，三条服务请求与执行记录重新关联成功，未匹配数为0：

| 场景 | 原验收器本轮结果 | 应如何解释 |
| --- | --- | --- |
| ACC_B02_set_speed_20 | FAILED：target_speed_kph | 模型目标约15.78 km/h，最终实际约15.67 km/h；原始速度预测偏差仍存在 |
| ACC_A04_static_obstacle_stop | FAILED：expected_target_actor_id | STOP保持停车，但pointer仍为NONE；未强制猜目标来改变评分 |
| QWF_02_lane_change_then_speed | SUCCEEDED | 两步流程和路线完成，但原验收只检查行为/终态等，未检查组合任务的数值速度；不能据此宣称20 km/h语义合同通过 |

换道复测具体观察到：

- 首步实际路线目标速度 `5.244940757751465 m/s`，不再是0。
- 首步约8.6 s完成换道，随后才进入第二步。
- 第二步使用模型预测的 `2.849416494369507 m/s`，约1.15 s后完成；计划终态 **SUCCEEDED / PLAN_COMPLETE**，随后恢复任务路线。
- 但指令要求20 km/h，第二步仅约10.26 km/h。不能用上述终态宣称显式速度要求满足，也不能据此宣称全83场通过。后续需补组合任务的数值参数验收，不能仅把计划SUCCEEDED当成用户任务成功。

## 尚未消除的问题

- **显式速度预测偏低：** 模型输出、标签及loss均以m/s计量，未发现可直接修补的km/h转换错误。当前原始Head不应由命令hint硬覆盖。下一阶段应在原Train/Dev上审核速度分布与监督一致性，单独改善速度Head，再独立验证；不能把本轮失败验证样本直接回灌训练并继续称其为独立测试。
- **STOP目标NONE：** 静态障碍案例原始pointer已选NONE，本次不强行绑定场景Actor以追分；停车安全与目标绑定验收仍分别保留结果。
- **行人YIELD实际行为：** 字段及执行入口有回归测试，但本轮没有新增真实行人横穿闭环，不能宣布行人让行效果已通过。
- **其他动作的速度null：** 本次只改有直接闭环证据的普通换道，不批量更改KEEP_LANE、TURN、AVOID、RETURN的速度政策；这些仍需按各自继承/默认值合同逐项验证。

## 原始证据

服务器根目录：`<server-workspace>`。

- `adapter_same_head_ab_fix_01.json`：同Head A/B及来源哈希。
- `live_cases_fix_01/`：三场修复后定点运行，含原参数、服务原始输出和控制日志。
- `joined_fix_01.json`：服务器同次关联；本机复制后重新生成为 `joined_fix_local_verified.json`，3条成功、0条未匹配。
- `live_fix_evidence_20261111.tar.gz`：修复后证据包，两端SHA256一致：`2dabad0b5f0a2a8aa28253519b9a43557ed5b7938039173f01b2521ce990ae90`。

上述文件已复制到本机 `artifacts/live_layer_trace_20261111/`；原始修复前证据不覆盖。诊断18110服务已关闭，CARLA车辆Actor为0，生产18005服务保留。

本轮不把追踪模式延迟、重新导出的ONNX或Town03_Opt变体结果用作历史分数复现或正式Gate证据。
