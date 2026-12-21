# M8 稳定性修复验证记录

日期：2026-12-21
故障：创作请求返回 `502 创作失败：The read operation timed out`

## 根因（三层）

| # | 根因 | 性质 |
|---|---|---|
| 1 | `provider.py` httpx `timeout=60s`，reasoning 长创作单次要 >60s → `ReadTimeout` → app.py 包成 502 | 🔴 bug |
| 2 | `app.py` 每次 chat `new ModelProvider()`，`RateLimiter._last` 归零，限速状态不跨请求 → 连续请求撞平台 429 → 叠加退避 | 🔴 bug |
| 3 | 前端把裸英文错误 `The read operation timed out` 直接展示，无分类指引 | 🟡 体验 |

佐证：服务日志出现 `POST /api/projects/LIVE_DEMO/chat HTTP/1.1 502 Bad Gateway`；裸 API 单次调用仅 4s（模型本身不慢），证明超时来自客户端 timeout 与限速叠加。

## 修复

| 文件 | 改动 |
|---|---|
| `config/__init__.py` | Settings 新增 `llm_timeout_seconds`（env `LLM_TIMEOUT_SECONDS`，默认 180） |
| `provider.py` | ① `RateLimiter.shared()` 按 endpoint 类级共享，跨请求/实例保持节流，RPM 变化热更新；② client timeout 用配置值；③ `_post` 捕获 `ReadTimeout`/`TimeoutException`，有限重试（3 次）后抛清晰中文错误 |
| `.env` / `.env.example` | 新增 `LLM_TIMEOUT_SECONDS=180` |
| `frontend/index.html` | 错误按超时/限流分类给出中文指引，提示可重试或关闭 L2 |
| `tests/test_m8_timeout_fix.py` | 7 项针对性测试（Mock，非真实网络） |

## 验证结果（真实）

- 针对性测试 **7/7 PASS**：超时配置默认 180、env 覆盖、限速器同 endpoint 共享、异 endpoint 隔离、ReadTimeout 清晰中文错误、有限重试、client 使用配置超时。
- 全量回归 **59/59 PASS**（跳过 real_model）。
- 真实服务重启后创作端到端：`status=PASS`，返回完整创作文本，10 项校验齐全，`/api/health` 正常——不再 502。

## 残留约束（诚实声明）

- 免费模型 1 RPM 仍是平台硬限制；本次修复消除的是"本可避免的超时与 429 叠加"，连续创作仍需间隔约 60s。
- 根治提速需用户决策：充值至 10 RPM（改 `LLM_RATE_LIMIT_RPM=10`）或换不限速主力模型。配置层已支持，无需改代码。
