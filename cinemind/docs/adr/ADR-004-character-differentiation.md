# ADR-004: 以「身份锁 + 差异轴 + 表演指纹门禁」消除角色脸谱化

## Status
Accepted（2026-12-23，替代 ADR-003 中仅覆盖「身份锁定」的 M03 设计缺口）

## Context
蓝图 22 落地后，系统已能确定性编译 12 模块规格，但角色仍高度脸谱化、同质化。代码取证结论：

1. `spec/orchestrator.py` 对所有角色、所有阶段硬编码同一微表情 `E-001`、同一视线 `E-004`、同一句 `expression="与阶段情绪一致"`；`CameraSpec` 也共享固定景别/角度/运镜。同一项目的不同角色、不同阶段、不同题材共享同一套表演指纹。
2. `spec/schema.py` 的 `Character` 只有 `face/hair/wardrobe/props/identity_lock/immutable_fields` —— 只保证「不换脸」，不表达「这个人是谁」（气质、行为基线、说话节奏、习惯动作、情绪触发、关系位势）。
3. `craft/micro_expression.yaml` 仅 4 项、`craft/performance.yaml` 仅 4 项，均为无主体、无情绪分区的通用生理动作，缺少「情绪 → 多候选」的映射。
4. `verify/spec_auditor.py` 15 项检查中 `identity_lock` 只查锁定语是否存在，门禁不审角色差异度与表演去重率，同质化默认放行。

约束：`hy4-flash-free` 免费层 1 RPM；必须保持「同一 brief 编译 3 次哈希一致」与既有 95 项回归基线；不得用随机性换多样性。

## Decision
选择 **方案 A：结构化差异轴 + 稳定哈希选候选 + 门禁去重**，不改 Python 引擎即可增删词表。

- `Character` 增六条可观察差异轴（`temperament / behavior_baseline / speech_rhythm / habit_gesture / emotion_trigger / relation_stance`）+ `trait_ids`；`Performance` 增 `character_id` + `expression_ids`。
- 新增 `craft/character_traits.yaml`（6 轴 × 4 候选，X- 前缀），扩充 `micro_expression.yaml`（E-005~E-012）与 `performance.yaml`（P-005~P-008），每项带 `axis / emotion / effect / conflicts / risk_tags`，禁止抽象形容词直接填槽。
- `SpecOrchestrator` 用 `sha256(brief|char_id|stage_id|emotion)` 稳定哈希 + `used` 线性探测，按 `(角色, 阶段, 情绪)` 从候选池确定性选不同工艺项；同项目多角色同轴互斥、跨阶段微表情/表情去重。
- Spec Gate 增 `character_differentiation`（六轴齐全、抽象脸谱词拦截、多角色差异度、角色表演绑定）与 `performance_variety`（占位句拦截、同阶段共用微表情拦截、跨阶段去重率）。
- `SpecCompiler` 渲染 M03 差异轴与 M08 角色绑定；`REQUIRED_FIELDS` 增角色行为基线、说话节奏与表演角色绑定。

### 备选方案与权衡

| 方案 | 收益 | 代价 / 风险 | 结论 |
|---|---|---|---|
| A. 差异轴 + 稳定哈希 + 门禁（采纳） | 完全确定性、可复现、零额外 LLM 调用、可审计、改词表即改能力 | 表达上限受工艺词表规模约束；同情绪候选耗尽后需扩词表 | **采纳** |
| B. 每角色独立 LLM Worker + 盲审打分 | 角色声纹上限更高，能处理复杂人物弧光 | 1 RPM 限速下串行化、成本与延迟成倍上升；引入非确定性，破坏「3 次哈希一致」验收；难以逐字段追溯 | 作为 `use_spec_llm` 可选增强，不作默认 |
| C. 仅扩容词表，不改 Schema 与门禁 | 改动最小 | 无法解决「同角色跨阶段一致 vs 跨角色差异」的结构性矛盾；程序仍不拦同质化 | 否决 |

## Consequences
- **变得更容易**：角色差异可程序判定（六轴不重复、表演指纹去重率）；词表即能力，增改角色行为不改 Python；同一 brief 仍逐字符可复现。
- **变得更难**：新词表项必须带 `axis/emotion/effect` 与可观察行为描述，且要维护 `conflicts`；`Character`/`Performance` 新增字段虽设默认值向后兼容，但手工构造规格时需填全才能过门禁。
- **不放行项**：六轴缺项、抽象脸谱词（"温柔/高冷"无具体动作）、"与阶段情绪一致"占位句、多角色共用同一微表情，全部 FAIL 而非静默通过。
- **待演进**：角色弧光（同一角色跨阶段性格变化）目前由情绪候选变化体现，尚未建独立 `ArcSpec`；需要时再写 ADR-005。
