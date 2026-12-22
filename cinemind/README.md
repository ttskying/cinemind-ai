# CineMind AI — 全阶段实现（含可运行入口）

> Grounded Creative Agent｜有事实约束的自主创作智能体
> 当前进度：**M1–M6 核心 + M7 入口层 + M8 稳定性修复 + M9 实时进度 + 审计 P0/P1 修复**｜依据收敛版 V1.0
> 测试：**74 项全过**（43 核心 + 9 入口层 + 7 超时修复 + 7 进度显示 + 8 审计修复链路回归）+ 真实模型调用单独通过

## 快速启动

```bash
pip install -e .
cp .env.example .env      # 填入 LLM_API_KEY
python app.py doctor                                   # 环境自检
python app.py serve --host 127.0.0.1 --port 8000       # Web 服务
# 浏览器打开 http://127.0.0.1:8000
```

其他启动方式：

```bash
python -m pytest tests -m "not real_model" -v   # 74 passed（Mock）
python -m pytest tests/golden -m real_model -v  # 真实 LLM（限速 1 RPM）
python app.py chat PRJ_001 "雨中竹林的古装女子"   # 命令行创作
```

## 已实现（M1–M7）

| 阶段 | 模块 | 文件 |
|---|---|---|
| M1 地基 | 可信状态/增量变更/L1 十项/模型适配/Agent | `core/`, `provider.py`, `agent.py`, `tools/registry.py` |
| M2 大脑 | 宪法定稿/提示词编译/L2 独立审查/四态报告 | `constitution.md`, `compile/compiler.py`, `verify/l2_review.py`, `verify/report.py` |
| M3 记忆 | 历史回滚/经验分级/中文分词检索 | `memory/` |
| M4 眼睛 | inspect_media/L3 媒体验证/三层分析 | `tools/media_tools.py`, `verify/l3_media.py` |
| M5 生成闭环 | 生成接入/成本控制/双锚点/接缝检测 | `tools/gen_tools.py`, `compile/anchors.py` |
| M6 验收 | 16 植入错误/反例/指标/交付红线 | `tests/`, `docs/metrics-report.md` |
| **M7 入口层** | **FastAPI API / 持久化 / 三栏对话界面 / CLI** | `app.py`, `storage.py`, `frontend/index.html` |
| **M8 稳定性** | **超时治理 / 限速器跨请求共享 / 友好错误** | `provider.py`, `config/__init__.py`, `frontend/index.html`, `tests/test_m8_timeout_fix.py` |
| **M9 实时进度** | **阶段埋点 / 限速倒计时 / 前端轮询 / 项目隔离** | `progress.py`, `agent.py`, `provider.py`, `app.py`, `frontend/index.html`, `tests/test_m9_progress.py` |

## M8 稳定性修复（创作 502 超时故障）

故障现象：创作请求返回 `502 创作失败：The read operation timed out`。
根因与修复（三层，均已验证）：

| 根因 | 修复 |
|---|---|
| httpx `timeout=60s` 太短，reasoning 长创作超 60s | 新增 `LLM_TIMEOUT_SECONDS`（默认 180s），provider 用配置值 |
| 每次 chat `new ModelProvider()` 导致限速状态丢失 → 连续请求撞 429 | `RateLimiter` 改为按 endpoint 类级共享，跨请求/实例保持节流 |
| 裸英文超时错误直接显示给用户 | ReadTimeout 有限重试 + 清晰中文错误；前端按超时/限流分类提示 |

配置：`.env` 增加 `LLM_TIMEOUT_SECONDS=180`（充值 10 RPM 后可调 `LLM_RATE_LIMIT_RPM=10`）。

## M9 实时进度显示（解决"一直等不知道是否正常"）

创作全程按真实阶段回报，前端 1 秒轮询，不再显示假计时器：

`queued → context（加载事实/约束）→ llm（AI 创作）→ limit_wait（限速倒计时）→ l1 → l2 → delivery → done/error`

| 能力 | 实现 |
|---|---|
| 线程安全阶段追踪 | `progress.py` 的 `Progress` 类，按 project_id 隔离，支持 `update/mark_wait/finish/fail` |
| 真实限速倒计时 | `RateLimiter.wait(on_tick=...)` 逐秒回调，前端显示"约 Ns"剩余等待 |
| 阶段埋点 | `agent.py` 在 context/llm/l1/l2/delivery 五处 `_progress_update` |
| 查询接口 | `GET /api/progress/{project_id}`，无任务返回 idle |
| 前端进度条 | 进度条 + 阶段文字 + 倒计时，错误按 timeout/429 分类中文提示 |

验证：`tests/test_m9_progress.py` 7/7 PASS（初始态/阶段更新/倒计时/finish-fail/项目隔离/逐秒回调/接口）；
真实 HTTP 端到端见 `tests/verify_progress_e2e.py`。

## API 一览

| 方法 | 路径 | 功能 |
|---|---|---|
| GET | `/api/health` | 健康检查（只暴露配置状态，不暴露密钥） |
| POST | `/api/projects` | 新建项目 |
| GET | `/api/projects` | 项目列表 |
| GET | `/api/projects/{id}` | 项目详情 |
| DELETE | `/api/projects/{id}` | 删除项目 |
| POST | `/api/projects/{id}/chat` | 创作（Agent→L1→L2→四态，落盘留痕） |
| GET | `/api/progress/{id}` | 创作实时进度（阶段/倒计时/步骤数），无任务返回 idle |
| GET | `/api/projects/{id}/state` | 项目事实/约束/事件/证据 |
| GET | `/api/projects/{id}/versions` | 变更历史 |
| POST | `/api/projects/{id}/validate` | 纯程序 L1 复检 |
| POST | `/api/projects/{id}/export` | 导出项目 |

## 验证

- `docs/validation-g1.md` — G1 验证记录
- `docs/metrics-report.md` — 第 14.2 节指标报告
- `docs/traceability-matrix.md` — **78 项追溯矩阵**（R001–R066 模块存在性 + R067–R078 审计修复链路验证；已附审计修正声明，不得以"全 PASS"等同端到端生效）
- `docs/delivery-template.md` — 交付报告模板 + 红线
- `docs/adr/ADR-001-model-provider.md` — provider 顶层模块设计例外
- `docs/adr/ADR-002-runtime-entry-layer.md` — 入口层清单外新增设计例外

**真实 HTTP 端到端（2026-12-21）**：`GET /api/health` 全绿；`POST /api/projects` 创建成功；
`POST /chat` 返回 `status=PASS`、10 项校验、四态报告、诚实声明；前端中文渲染正常。
`GET /api/progress/{id}` 空闲返回 idle，创作期间按阶段回报（见 `verify_progress_e2e.py`）。

## 设计基线

- 权威设计：收敛版《CineMind 系统实现文档 V1.0》（设计哲学 10 条）
- 执行依据：`../CineMind-执行规范与验证标准.md`
- 排期：`../CineMind-开发计划-v2-收敛版.md`
- 30 章规格书 §20/§21 作为 API 与界面的 L3 参考补充

## 已知限制（诚实声明）

- 图像/视频 AI 生成接口未接入：`gen_tools` 明确返回 UNKNOWN，不伪造；本地 ffmpeg 拼接/抽帧为等价已验证工作流。
- L2 独立审查仅 1 次真实调用冒烟，未做 A/B 盲评（V1 范围外）。
- 未接入真实生成媒体前，不得宣称成片效果/无卡顿已验证。
- 免费模型限速 1 RPM：含 L2 的完整创作需等待 60 秒以上，界面已明确提示；M7 测试用 Mock Provider，不冒充实测。
- 参考素材上传按钮为占位（后续版本接入）。
- 审计修复说明：`../CineMind-Audit/20-P0P1修复验证报告.md`（P0 阻断已解除；真实 LLM 质量与生成→L3 闭环仍为 UNKNOWN）。

## 下一步（V1 范围外 backlog）

接入 1 个真实图像 + 1 个真实视频生成接口；A/B 盲评（≥50 任务）；长项目差异快照压缩（R5）；参考素材上传。
