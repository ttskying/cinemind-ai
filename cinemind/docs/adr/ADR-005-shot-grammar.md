# ADR-005: 逐阶段镜头语法（全局风格锁定 + 分镜调度 + 轨迹门禁）

## Status
Accepted（2026-12-23，扩展 ADR-003/ADR-004 的 12 模块骨架）

## Context
ADR-004 解决了**角色脸谱化**后，代码取证显示「画面模板化」仍存在：

1. `spec/orchestrator.py` 的 `CameraSpec` 是**整片单值**：`shot_size=one("C-007")`、`angle=one("C-009")`、`movement=one("C-011")`、`composition_rule=pick("composition")`、`lighting.source=pick("lighting")`、`ratio="1:3"` —— 开场建立、事件推进、情绪转折、收束定格四段共享一套镜头参数。
2. `compile/shot_grammar` 概念的镜头词表已有：`craft/camera.yaml` 明确区分景别（C-006/007/008）、角度（C-009/010）、运镜（C-011/012/003）、出入镜（C-013），`craft/lighting.yaml` 有 6 条光位、`composition.yaml` 有 5 条构图 —— **词表够用，编排没用**。
3. `spec/orchestrator.py` 的 `Change.completion` 全片硬编码 `"cut"`，未与叙事功能绑定；景别跨级（如全景直接跳特写）无显式切换约束。
4. `verify/spec_auditor.py` 的 `field_completeness` 不查分镜字段，`shot` 相关无门禁：全片单机位、单景别、单光位默认 PASS。

约束：`hy4-flash-free` 免费层 1 RPM；必须保住「同一 brief 编译 3 次哈希一致」与 100 项回归基线；不得用随机数换多样性。

## Decision
选择 **方案 A：叙事功能驱动的逐阶段镜头语法（数据即能力）+ 门禁**，不改 12 模块骨架，不新增 LLM 调用。

- 新增 `craft/shot_grammar.yaml`：三种「工艺项」G-001~G-004（建立/推进/转折/收束），以及 `functions` 映射，为每个叙事功能给出候选景别/角度/运镜/构图/光源/光比/`cut_methods` 与 `continuity` 连续性约束；有 `conflicts` 与 `risk_tags`。
- `Stage` 增 `shot_function` 与 `shot_cue`（逐阶段分镜调度载体）；`spec/orchestrator.py` 新增 `_infer_shot_function`、`_build_shot_cues`：按 `(输入|阶段|功能)` 稳定哈希 + `used` 线性探测选候选，避免同景别/同运镜/同光位重复；`Change.completion` 改由 `shot_cue.cut_method` 决定（`cut` / `match_cut`），不再全片一律 `cut`。
- `compile/spec_compiler.py` 的 `_M07` 在时间码兜底线后追加「分镜：功能/景别/角度/运镜/构图/光源/光比/切换」；M05 保留全局风格锁定语。
- `spec/registry.py`：`REQUIRED_FIELDS` 增 `timeline.stages[].shot_function` 与 `shot_cue`。
- `verify/spec_auditor.py`：新增 `shot_grammar`（分镜字段齐全、叙事功能已注册、切换方式属允许集、完成方式合法、禁未受控形变词）与 `shot_variety`（≥2 阶段时景别/运镜/构图/光位/光比必须变化；景别跨级须显式 `cut/match_cut`）。

### 备选方案与权衡

| 方案 | 收益 | 代价 / 风险 | 结论 |
|---|---|---|---|
| A. 叙事功能 → 逐阶段分镜调度 + 门禁（采纳） | 完全确定性、可复现、零额外 LLM 调用、可审计、改 YAML 即改分镜能力 | 分镜候选受词表规模约束（每功能每字段约 2-3 项）；每阶段实际时长仍由 M07 均分 | **采纳** |
| B. 每阶段一个独立镜头 LLM / 视觉规划模型 | 分镜创意上限高、能自适应复杂场面 | 1 RPM 下串行化、成本与延迟翻倍；引入非确定性，破坏「3 次哈希一致」；字段难追溯 | 作为可选 `use_spec_llm` 增强，不作默认 |
| C. 只扩词表不改 Stage 与门禁 | 改动最小 | 仍无法逐阶段表达与验收「该阶段该谁拿什么镜头」；同模板化不拦 | 否决 |

**核心取舍**：把「景别/机位/运镜/光位」从「整片一个值」变成「叙事功能上的函数」，同时保留全局风格锁与确定性可复现；自由在内容（故事→功能判定），不在结构。

## Consequences
- **更容易**：分镜有可程序判定的依据（功能→允许集合→切换方式）；词表增删功能不改 Python；同一 brief 仍逐字符可复现；编译器渲染出可直接消费的分镜表。
- **更难**：新增叙事功能须在 `shot_grammar.yaml` 配 7 类候选并通过 `shot_grammar` 校验；所有阶段默认 4 段均分时长，**尚未做 DP 最优切点**（`SegmentPlanner` 是长视频分段求解，不是时间轴内阶段时长分配）。
- **不放行项**：缺 `shot_cue`、叙事功能为空/未注册、切换方式不在允许集、`completion` 非法或为 `morph/melt`，均 FAIL；≥2 阶段整片同景别/同运镜/同光位/同光比、或景别跨级无显式切换，`shot_variety` FAIL。
- **待演进**：局部剪影、转场类型（xfade 等）与「同功能多阶段」的镜头推进幅度（推拍速度/景别递进）是后续 `shot_grammar` v0.2 的候选扩展；`Change.completion` 目前只接受 `cut/match_cut`，尚未启用 `motion_continue / exposure_match / xfade`。
