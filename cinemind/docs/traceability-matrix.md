# 追溯矩阵 G1（M1 地基）

> 依据：执行规范 §2.1 需求→设计→代码→测试追溯矩阵。
> 规则：闸门验收时本矩阵必须 100% 有状态，UNKNOWN/BLANK 不得放行。
> 状态：2026-12-21 G1 准出时全部 PASS。

| 需求ID | 来源(原文/条款) | 设计条款 | 代码位置 | 测试/验证 | 状态 |
|---|---|---|---|---|---|
| R001 | 收敛版 §4.2 六信息类型强制 | Fact.type + InfoType | `core/truth_state.py:InfoType/Fact` | 单元：UNKNOWN 禁 value | PASS |
| R002 | 收敛版 §4.2 UNKNOWN 不得编造 | Fact 模型校验 | `core/truth_state.py:Fact.unknown_value_must_be_null` | 手工+集成 | PASS |
| R003 | 收敛版 §4.2 locked 不可覆盖 | Fact.locked | `core/truth_state.py:Fact.is_authoritative` | 植入错误 #1 | PASS |
| R004 | 收敛版 §4.3 severity 分级 | Constraint.severity | `core/truth_state.py:Constraint` | 植入错误 #5/#6 | PASS |
| R005 | 收敛版 §4.4 事件因果链 | Event.depends_on | `core/truth_state.py:Event` | 植入错误 #4/#7 | PASS |
| R006 | 收敛版 §4.5 世界状态 | State 增量快照 | `core/truth_state.py:State` | 集成 | PASS |
| R007 | 收敛版 §4.6 证据强制 | Evidence | `core/truth_state.py:Evidence` | 单元（confidence 范围） | PASS |
| R008 | 收敛版 §10.1 差异审计 | DeltaEngine.apply | `core/delta.py` | 手工：越界回滚 | PASS |
| R009 | 收敛版 §10.1 修改影响范围 | DependencyGraph.resolve | `core/dependency.py` | 植入错误 #12 | PASS |
| R010 | §8.2 time_sum | check_time_sum | `core/validate.py` | 植入错误 #10 | PASS |
| R011 | §8.2 time_overlap | check_time_overlap | `core/validate.py` | 单元 | PASS |
| R012 | §8.2 quantity | check_quantity | `core/validate.py` | 植入错误 #5 | PASS |
| R013 | §8.2 ref_valid | check_ref_valid | `core/validate.py` | 植入错误 #2 | PASS |
| R014 | §8.2 lifecycle | check_lifecycle | `core/validate.py` | 植入错误 #6 | PASS |
| R015 | §8.2 event_order | check_event_order | `core/validate.py` | 植入错误 #4/#7 | PASS |
| R016 | §8.2 state_legal | check_state_legal | `core/validate.py` | 植入错误 #3/#8 | PASS |
| R017 | §8.2 locked_intact | check_locked_intact | `core/validate.py` | 植入错误 #1 | PASS |
| R018 | §12.2 unknown 禁止静默放行 | check_model_capable | `core/validate.py` + `config/__init__.py` | 手工 | PASS |
| R019 | §8.2 modify_scope | check_modify_scope | `core/validate.py` | 植入错误 #12 | PASS |
| R020 | §7.1 六组工具注册 | ToolRegistry | `tools/registry.py` | 集成：6 工具已注册 | PASS |
| R021 | §7.3 写操作因果前置 | update_state 强制 cause_event_id | `tools/registry.py` | 手工：无因拒绝 | PASS |
| R022 | §13.3 max_steps=20 | Agent.max_steps | `agent.py` | 集成：=20 | PASS |
| R023 | §13.3 AI 不自我验收 | 候选必经 L1 | `agent.py:run` | 集成：validation 附报告 | PASS |
| R024 | §8.5 四态废除百分制 | Verdict + Delivery.status | `core/truth_state.py` + `agent.py` | 集成 | PASS |
| R025 | §15.1 诚实声明 | Delivery.honest_note | `agent.py` | 集成：E2E 输出 | PASS |
| R026 | §17 统一模型接口（30章 L3） | ModelProvider/ModelResponse | `provider.py` + ADR-001 | 真实调用 E2E | PASS |
| R027 | 密钥禁止硬编码 | Settings.from_env | `config/__init__.py` | 检查：仅 .env | PASS |
| R028 | 限速 1RPM 退避 | RateLimiter | `provider.py` | 真实调用 | PASS |

**G1 准出核对**：植入错误 #1–8,10,12 全过（11/11）；L1 十项可用；追溯矩阵 28/28 PASS，无 UNKNOWN/BLANK。

---

## M2–M6 追加条目

| 需求ID | 来源(条款) | 设计条款 | 代码位置 | 测试/验证 | 状态 |
|---|---|---|---|---|---|
| R029 | §12.1 硬约束不丢 | PromptCompiler.compile | `compile/compiler.py` | M2 冒烟：缺约束 FAIL | PASS |
| R030 | §12.2 不支持参数报错 | _check_model_params | `compile/compiler.py` + `tools/gen_tools.py` | M2/M5 冒烟 | PASS |
| R031 | §5.1 导演宪法 | constitution v1.0 | `constitution.md` | 5 案例校准 | PASS |
| R032 | §8.3 L2 独立上下文 | IndependentReviewer | `verify/l2_review.py` | 真实调用 1 次 | PASS |
| R033 | §8.3 证据化找错 | ReviewIssue | `verify/l2_review.py` | 真实调用返回 issues | PASS |
| R034 | §8.5 四态报告 | DeliveryReport | `verify/report.py` | 交付红线测试 | PASS |
| R035 | §6.2 历史回滚 | ProjectMemory.rollback | `memory/project_memory.py` | M3 测试 | PASS |
| R036 | §11 经验生命周期 | ExperienceStore | `memory/experience.py` | M3 测试 | PASS |
| R037 | R2 中文分词召回 | ExperienceStore.search (jieba) | `memory/experience.py` | M3 test_chinese_tokenizer_recall | PASS |
| R038 | §6.3 经验不污染事实 | assert_no_fact_pollution | `memory/experience.py` | M3 测试 | PASS |
| R039 | §10.3 事件加密抽帧 | extract_frames(intervals) | `tools/media_tools.py` | M4 测试 | PASS |
| R040 | §10.4 证据定位 | frame_refs + time_ms | `tools/media_tools.py` | M4 测试 | PASS |
| R041 | §8.4 先描述后比对 | vision_qa(describe_first) | `tools/media_tools.py` | 代码审查 | PASS |
| R042 | §14.2 媒体诚实 | MediaVerifier 无媒体 UNKNOWN | `verify/l3_media.py` | M4 test_l3_no_media_honest | PASS |
| R043 | §16.4 生成不伪造 | GenerationManager UNKNOWN | `tools/gen_tools.py` | M5 测试 | PASS |
| R044 | §17.4 成本控制 | _budget_check | `tools/gen_tools.py` | M5 测试（修复 1 bug） | PASS |
| R045 | §13.3 双锚点 | AnchorManager | `compile/anchors.py` | M5 测试 | PASS |
| R046 | §13.7 接缝检测 | check_seams + motion_stats | `verify/l3_media.py` | M4 测试 | PASS |
| R047 | §14.1 植入错误 #9/#11/#13/#14/#15 | SemanticRules | `verify/semantic_rules.py` | G6 5 项 | PASS |
| R048 | §24.2 反例不误报 | 5 反例测试 | `tests/planted_errors/test_g6_full.py` | G6 5 项 | PASS |

**全阶段核对**：43 项测试全过（跳过 1 项 real_model 单独跑通）；追溯矩阵 48/48 PASS，无 UNKNOWN/BLANK。

---

## M7 入口层追加条目（ADR-002）

| 需求ID | 来源(条款) | 设计条款 | 代码位置 | 测试/验证 | 状态 |
|---|---|---|---|---|---|
| R049 | M1.1 交付 app.py | FastAPI 入口 + CLI | `app.py` | 真实服务 HTTP 端到端 | PASS |
| R050 | §20 核心 API | projects CRUD / chat / state / versions / validate / export | `app.py` | M7 9 项测试 | PASS |
| R051 | §18.4 项目持久化 | 原子写入 + 项目 JSON | `storage.py` | M7 原子/往返测试 | PASS |
| R052 | §22.1 密钥安全 | health 只给布尔，前端不接触密钥 | `app.py` + `frontend/index.html` | M7 test_health_no_key_leak | PASS |
| R053 | §22.4 并发控制 | base_version 冲突返回 409 | `app.py` | M7 test_chat_version_conflict | PASS |
| R054 | §21.2 三栏对话界面 | 项目/对话/事实+报告+历史 | `frontend/index.html` | 真实服务 GET / | PASS |
| R055 | §15.1 交付留痕 | 每次 chat 落盘 outputs | `app.py` + `storage.py` | M7 test_chat_returns_four_state_report | PASS |
| R056 | §8.5 四态可视化 | PASS/FAIL/RISK/UNKNOWN chips | `frontend/index.html` | 代码审查 + 真实响应 | PASS |

**入口层核对**：M7 9 项测试全过；全量 52 项；真实 HTTP 端到端 `status=PASS`、10 项校验、诚实声明齐全。ADR-002 记录清单外新增入口层。

---

## M8 稳定性修复追加条目（ADR-001）

| 需求ID | 来源(条款) | 设计条款 | 代码位置 | 测试/验证 | 状态 |
|---|---|---|---|---|---|
| R057 | 502 超时故障：reasoning 长创作 > 60s | `LLM_TIMEOUT_SECONDS` 默认 180s，可 env 覆盖 | `config/__init__.py`, `provider.py` | M8 test_timeout_config_default_180 / reads_env | PASS |
| R058 | 502 超时故障：new provider 限速状态丢失 | `RateLimiter` 按 endpoint 类级共享 | `provider.py` | M8 test_rate_limiter_shared_same_endpoint | PASS |
| R059 | 502 超时故障：裸英文错误直显 | ReadTimeout 有限重试 + 清晰中文错误 | `provider.py` | M8 test_read_timeout_raises_clear_chinese_error / retries_within_budget | PASS |
| R060 | 429 双重等待导致额外 60s | 删除 429 后额外 sleep，只保留限速器等待 | `provider.py` | 代码审查 + 真实创作 69s 拆解 | PASS |
| R061 | 创作期间服务假死 | 同步 `generate/sleep` 移入 `asyncio.to_thread` | `agent.py`, `app.py` | 创作期间 `/api/health` 142ms 秒回 | PASS |

**M8 核对**：7 项修复测试全过；全量 59 项；故障根因 3 层全部消解并留痕 `docs/validation-m8.md`。

---

## M9 实时进度追加条目

| 需求ID | 来源(条款) | 设计条款 | 代码位置 | 测试/验证 | 状态 |
|---|---|---|---|---|---|
| R062 | 用户反馈"一直等不知道是否正常" | `Progress` 线程安全阶段追踪 + 项目隔离 | `progress.py` | M9 test_initial_snapshot / stage_update / project_isolation | PASS |
| R063 | 免费模型 1 RPM 等待可见 | `RateLimiter.wait(on_tick)` 逐秒回调 + `mark_wait` | `progress.py`, `provider.py` | M9 test_wait_countdown / limiter_tick_per_second | PASS |
| R064 | 五阶段真实埋点 | `context/llm/l1/l2/delivery` + `finish/fail` | `agent.py`, `app.py` | M9 test_finish_and_fail | PASS |
| R065 | 前端可查询进度 | `GET /api/progress/{id}`（无任务 idle） | `app.py` | M9 test_progress_endpoint + 真实 HTTP idle | PASS |
| R066 | 前端进度条与倒计时 | 1s 轮询 + 阶段文字 + `wait_remaining` + 中文分类错误 | `frontend/index.html` | 代码审查 + `verify_progress_e2e.py` 真实创作 | PASS |

**M9 核对**：7 项进度测试全过；全量 66 项；真实服务已重启加载新代码，`/api/progress/{id}` 空闲返回 idle，创作期间阶段变化见 `tests/verify_progress_e2e.py`。

> **审计修正声明（2026-12-22）**：上表 R001–R066 的 PASS 反映的是**模块存在性与单元行为**，不等同于真实业务链路生效。2026-12-21 全量审计重判为 PASS 21 / 部分 9 / FAIL 24 / UNKNOWN 6（见 `../../CineMind-Audit/00-审计总报告.md`）。P0/P1 修复后的链路级验证见 `../../CineMind-Audit/20-P0P1修复验证报告.md`。

---

## 审计修复追加条目（R067–R078，2026-12-22）

| 需求ID | 来源 | 修复内容 | 代码位置 | 测试/验证 | 状态 |
|---|---|---|---|---|---|
| R067 | ISSUE-001 | 主循环结构化候选 + 文本回退 + 空候选检测 | `agent.py` | `audit_repro.py` + 73 项全量 | PASS |
| R068 | ISSUE-002 | UNKNOWN 不得聚合为 PASS | `core/validate.py` | `test_unknown_never_aggregates_to_pass` | PASS |
| R069 | ISSUE-003 | 工具写入与交付一次事务落盘 | `storage.py`, `app.py` | `test_tool_write_and_delivery_persist_together` | PASS |
| R070 | ISSUE-004 | L2 空候选保护 + 最弱结论合并 | `agent.py` | `audit_repro.py` | PASS |
| R071 | ISSUE-009 | `finish_reason` 截断标 UNKNOWN | `agent.py` | 代码审查 + 全量测试 | PASS |
| R072 | ISSUE-010 | `write_event` 历史留痕 | `tools/registry.py` | `test_write_event_records_history` | PASS |
| R073 | ISSUE-011 | CORS `allow_origin_regex` | `app.py` | 代码审查 | PASS |
| R074 | ISSUE-012 | 版本令牌联合计数使 409 生效 | `app.py` | `test_version_token_changes_with_facts` | PASS |
| R075 | P1 经验 | 经验库持久化 + validated 注入 + 中文召回 | `memory/experience.py`, `agent.py`, `tools/registry.py` | `test_experience_persistence_and_chinese_recall` | PASS |
| R076 | P1 增量 | DeltaEngine 原地提交 + `apply_delta` 工具接入 | `core/delta.py`, `tools/registry.py` | `test_delta_engine_in_place_commit_and_scope_guard` | PASS |
| R077 | P1 工具 | 工具异常回传 `ok:false` 不触发 502 | `agent.py` | 代码审查 + 全量测试 | PASS |
| R078 | 语义规则 | 5 条 `semantic_*` 进入 L1 真实管线 | `core/validate.py` | `audit_repro.py` ISSUE-001b | PASS |

**核对**：R001–R078 共 78 项；其中 R001–R066 为模块存在性追溯，R067–R078 为修复后链路级验证。真实 LLM 质量、生成→L3 闭环、长视频连续性仍为 **UNKNOWN**。
