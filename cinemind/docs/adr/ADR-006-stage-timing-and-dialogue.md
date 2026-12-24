# ADR-006 阶段时长按叙事功能分配 + 台词/环境声设计

- 状态：已采纳（2026-12-24）
- 关联：ADR-003 生产规格、ADR-005 镜头语法、蓝图 §七 P0/P2

## 背景

1. 时间轴原先把总帧数**均分**给各阶段（`i*frames//n`），导致「开场建立」「情绪转折」时长相同，
   与叙事节奏无关；虽有阶段时长字段，但无权重、无定格帧、无时长决策理由，无法审计。
2. M08 表演模块的 `line / lip_sync / dialogue_style` 长期为空，台词无工艺约束、无时间点，
   与环境声、口型对齐无程序绑定；M10 只有音乐曲线与音效点，缺少环境底噪连续性与对白时间轴。

## 决策

### 1. 阶段时长非均分（程序确定性）

- 在 `SpecOrchestrator.build_baseline_spec` 中新增阶段时长分配：
  - 基础权重按叙事功能：`establish 0.85 / advance 1.0 / turn 1.15 / close 1.1`；
  - 叠加稳定哈希 ±10% 微扰（同输入必得同一结果）；
  - 语义加权：含「转折/冲突/去世」×1.10；含「收束/定格/结尾」×1.05；含「建立/开场/交代」×0.95；
  - 依权重比例分配帧数，每段有下限 `min_frames = max(4, min(fps, frames//(2n)))`；
  - 余数用「距离目标最远者优先」逐帧补齐/扣减，保证 `Σ 阶段帧数 == 总帧数` 且首尾相接；
  - 收束阶段（close）保留 `hold_frames = max(2, round(fps*0.25))` 定格帧（只作为标注/留白说明，不改帧号区间）；
  - 每阶段写入 `weight`（占比）与 `duration_reason`（功能/帧数/占比/下限/定格，可审计字符串）。

### 2. 台词工艺库（`craft/dialogue.yaml`，D-001~D-006）

| ID | 工艺 | 约束要点 |
|---|---|---|
| D-001 | 克制短句 | 4-7 字，句间 0.5s 气口，尾音下沉 |
| D-002 | 连贯推进句 | 12-18 字，句尾不降调，速度略快 |
| D-003 | 先听后答 | 对方话毕留 0.6s，先点头再开口，复述末词 |
| D-004 | 气声收尾 | 句尾降一档+轻呼气，末字口型保持 0.2s |
| D-005 | 沉默承载 | 本阶段无一字台词，闭口，不配旁白 |
| D-006 | 画外声先入 | 声音早于画面 6 帧进入（J-cut） |

冲突声明：D-001↔D-002、D-005↔D-001/D-002；由 `CraftLibrary.resolve()` 先到优先消解。

### 3. 绑定与时间点（单一事实源）

- `_build_performances` 为每个 `(角色, 阶段)` 以稳定哈希选取 `D-xxx`（同项目尽量不重复），写入：
  - `Performance.dialogue_style`（ID + 名称 + 约束文本）
  - `Performance.speech_frames`：说话区间 `[起帧, 止帧]`；起帧在阶段前 1/6，止帧 = 起+55% 段长（不越界、留 1/5 段长气口）
  - `Performance.breath_after`（句尾气口帧数；沉默阶段为「无台词、呼吸承载」）
  - `Performance.line`：**程序不虚构台词文本**，只写可追溯填槽位 `⟨待填台词：…｜工艺约束⟩`
  - `Performance.lip_sync`（逐字对齐 / 全程闭口）
- 同源生成 `AudioSpec.dialogue_cues`（stage_id、character_id、dialogue_id、start/end_frame、silent、lead_frames）。
  `D-006` 的期望起帧保证距阶段首帧 ≥6 帧，`lead_frames` 实测为 6，`start_frame = speech_frames[0] - 6`。
- `AudioSpec.ambient_bed` 取自 `A-003`（跨段环境底噪连续，不重置不静音），`ambient_continuous=True`；
  `loudness_target` 留空——未实测响度不虚构数值。

### 4. 编译器与门禁

- `SpecCompiler._M08` 新增渲染：台词工艺 / 说话帧 / 句尾气口。
- `SpecCompiler._M10` 新增渲染：环境底噪（含跨段连续标记）、对白时间点（沉默显式标注「无台词」）。
- 新增 3 项 Spec Gate（总 19 → 22 项）与 3 项必填字段：
  - `stage_duration`：总帧守恒、末帧不越界、无非空阶段、理由与帧号一致、非均分（权重/帧数/定格）。
  - `dialogue_binding`：每表演行有合法 dialogue 工艺、说话帧在阶段内、沉默阶段无说话帧且口型闭合、
    D-006 提前量=6、M10 与 M08 同源一致。
  - `ambient_continuity`：环境底噪描述存在且连续、对白时间点齐全带工艺追溯、起止不倒置。
- `REQUIRED_FIELDS` 增：`timeline.stages[].duration_reason`、`performance[].dialogue_style`、`audio.ambient_bed`。

## 结果

- 12 组（6 时长×2 帧率）验证：总帧守恒、首尾相接、非均分、3 次 digest 一致。
  10s@24 → `alloc=[45,55,76,64]`，`fns=[establish,advance,turn,close]`，`holds=[0,0,0,6]`。
- 门禁 22 项、全量测试 **113 passed, 1 skipped**（新增 8 项专项）；回归集 5/5 PASS。

## 未做 / 限制（如实）

- 台词文本由 LLM/人工按槽位填，程序不生成具体台词内容。
- `hold_frames` 目前是标注（说明收束留白帧数），未从阶段帧号中扣除。
- 环境底噪与对白目前是**规格层**约束，尚无真实音频渲染与 L3 听感验证（无视频/音频模型档案）。
