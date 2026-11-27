# 目标、速度和组合任务：合同核对及同次执行诊断

日期：2026-11-11。结论：完成三次真实 CARLA + Student FP32 定点诊断，三条请求均可从实际输入关联到 Head、Adapter、编译计划及执行终态；**三场判定均为 FAILED，不是新的通过成绩**。

## 1. 合同核对

| 项目 | 当前实现 | 需要区分的问题 |
| --- | --- | --- |
| 让行目标 | `runtime/plan_validator.py` 仅强制 FOLLOW、AVOID_OBSTACLE 有目标；YIELD、STOP 可无目标。`student_adapter.py` 只为 FOLLOW、AVOID_OBSTACLE、SLOW_DOWN 输出 pointer 对应目标 | 历史850例中24步 YIELD 的正确 pointer 在 Adapter 被置空，是确定的信息丢失；但不等于24次实际让行失败。需要先明确是否要求目标绑定，再统一标签、Adapter、执行快照及验收 |
| 速度字段 | Validator 仅要求 SET_SPEED、SLOW_DOWN、FOLLOW 提供速度，Adapter 也只为这三类输出速度；其他动作允许 null | null 不普遍等于零速或模型错误：执行器可能继承当前速度，避障编译也有保守默认值。但继承到等待阶段的零速会造成真实执行问题 |
| 组合任务 | 当前 `runtime/orchestrator.py` 已为持久的“换道后保持速度”任务增加 SET_SPEED 允许项 | 不能再沿用旧版本“第二步被允许动作集合过滤”的结论。本轮两步均保留，失败发生在第一步执行 |
| 目标ID验收 | `scenario_extensions.py:note_qwen_plan` 支持感知ID到场景Actor的审计别名；验收要求指定 Actor 出现在绑定后的目标集合 | 不能把感知ID直接替换成场景真值来追分。STOP无目标与场景要求绑定目标存在口径差异，且本轮原始 pointer 已是 NONE，不能归为 Adapter 丢掉正确目标 |

YIELD 的完成类型限定为 HOLD_FRAMES；FSM 会在相关危险状态下保持/重置完成窗口。仅有行为名 YIELD 或 HOLD_FRAMES 终态，仍不足以证明“正确的人已通过”，还需要目标绑定、危险快照及实际轨迹。本轮未重跑行人 YIELD。

## 2. 三次同次执行证据

| 场景 | 同次观察 | 首要定位 |
| --- | --- | --- |
| ACC_B02_set_speed_20 | 原句要求20 km/h；请求 hint 为5.55556 m/s。Head与Adapter均为4.340601 m/s（15.626 km/h）；最终实际4.343389 m/s（15.636 km/h）。计划 SUCCEEDED，场景因 target_speed_kph FAILED | **FP32速度预测偏低**，不是安全限速或控制器无法跟踪20。控制器实际跟踪的是模型给出的低目标 |
| ACC_A04_static_obstacle_stop | Head选择 STOP、pointer=NONE；Adapter与编译计划 target_id=null。最终速度约0，无碰撞，计划 SUCCEEDED；场景目标绑定 expected_target_actor_id=blocker_001 未满足 | **动作执行与目标绑定验收不一致**。车辆从起步就保持停车，未验证行进中发现障碍后的制动；原始Head也没有选对目标，不能照搬历史YIELD的归因 |
| QWF_02_lane_change_then_speed | allowed_behaviors包含 CHANGE_LANE、SET_SPEED、STOP；Head、Adapter、编译计划均保留“左换道→设速”。首步速度被置null，实际路线应用 target_speed_mps=0；第一步12 s后 STEP_TIMEOUT，第二步未启动 | **换道运动速度的跨层继承问题**：当前路线继承零速，与超时证据吻合。尚需单点修复及回归验证因果。另第二步模型速度2.848749 m/s（10.255 km/h），也未达到原句20，属于独立问题 |

三次记录均以 request_id + service_run_id + execution_run_id + plan_id 关联，不靠复用的 scenario_cmd_000 猜测。保留实际四路输入张量的 shape/dtype/SHA256、十个 Head 输出、Adapter 计划、编译计划、控制尾帧、安全原因及终态。尾帧标为同一执行run，不冒充全部属于同一命令。三条请求均成功关联，无未匹配服务请求；本轮没有对应的同次 Teacher 重推理。

请求ID依次为：

- `qwen-e69ba2daa5d84a6ab46cb16dfb6f04b5`
- `qwen-b56e762179124eea89686fe30442c095`
- `qwen-248c2a55b05345b880e053e6bc4c742b`

## 3. 模型、源码和证据边界

- 本机项目基线：`d5f134e7`；服务器使用独立源码快照，不替换正在使用的仓库或服务。实际运行快照提交：`ff5bfec7fb588e0daaa5d03c7fed162de8570e47`。
- robust-v3 原权重 SHA256：`7f379c78c170228713e3d91b8e2eabd04172010ae0ed0b8cf71afe291fe6e805`。
- 原A2 ONNX文件不在当前环境；从上述权重重新导出诊断FP32，SHA256：`8dfc20a8b7a3d9dc196b145425d9a7f7be117219637cf950fd9b20af69825ad2`。**不是历史A2 ONNX字节复现**。
- 导出预检：3组合成输入×10输出，共30项 Torch/ORT 比较；最大绝对差 `5.7220458984375e-06`，追踪开/关计划完全一致。这只是数值及旁路一致性检查，不是准确率成绩。
- 地图为已有 Town03_Opt，使用真实 sensors/perception 路径；不是历史Town03全部条件的重现。追踪写盘、诊断超时及新导出均有边界，**不用于正式延迟Gate或历史83场分数对比**。
- 首轮因缺少依赖而在仿真前退出的记录保留，不冒充实际场景运行。成功补齐未修改依赖后才运行本报告三场。
- 诊断服务18110已停止，车辆Actor为0；原生产服务18005及CARLA进程保留。没有训练、改权重、改Adapter逻辑、改场景/评分或放宽安全门禁。

服务器证据根目录：`<server-workspace>`。

本机证据在仓库 `artifacts/live_layer_trace_20261111/`（本地artifact，不提交Git）：

- `live_cases_02/report.json`：原始运行参数、版本、场景SHA与验收结果。
- `live_cases_02/service/student_decisions.jsonl`：同次实际输入摘要、原始Head及Adapter输出。
- `live_cases_02/<场景>/console.log`、`logs/*.jsonl`、`images/`：执行原始记录及RGB。
- `joined_local_verified.json`：复制后在本机重新关联，3条成功、0条未匹配；包含执行日志SHA256。
- `model_preflight/preflight.json`：导出及旁路一致性预检。
- `live_evidence_20261111.tar.gz`：本机/服务器 SHA256 一致，`196501529b7e351767418362e11705da76481ba1bb042414200db4434ae90f39`。

## 4. 改动和验证

仅为 Student HTTP 服务增加默认关闭的 `--layer-trace`，附带旁路快照、预检、三场定点驱动、同次关联工具和测试；不改变返回计划。诊断会增加开销，不能拿开启后的延迟作正式成绩。

- 本机：trace、join和此前逐层分析测试合计 **21 passed**。
- 服务器：trace、join及既有服务测试合计 **13 passed**。
- `git diff --check` 通过；没有宣称整个仓库测试全部通过，也未推送GitHub。

## 5. 下一步优先级

1. 先统一“横向动作 speed=null 时应采用何种非零巡航意图”的桥接合同，明确区分等待停车与用户巡航意图；修复零速继承并覆盖起步、等待恢复、低限速与危险禁止换道回归，不能硬编码场景ID或直接无条件抄模型速度。
2. 单独改善显式数字速度的 FP32 预测/监督口径，再看 INT8 的额外衰减；量化优化不能修复本轮已有的FP32目标偏差。
3. 对YIELD先确定目标应否成为必填、如何影响放行条件；保留历史24例的离线证据，补真正行人场景的同次目标/危险快照，再决定Adapter修改。STOP停车安全与“正确绑定了某Actor”分别计分，不隐去任何一项失败。

本轮完成核对和留证，不同时实施上述三个修复，以免改变多个层后失去可归因性。
