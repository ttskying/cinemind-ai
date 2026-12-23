# MEMORY · 踩坑记忆与工作手册（种子）

> 来源：CineMind 历次真实审计与线上故障，非猜测。新教训入库请用 `DirectorBrain.add(layer="pitfall")`。

| ID | 场景 | 教训 | 落点 |
|---|---|---|---|
| P-001 | BeatAPI 免费层 | `hy4-flash-free` 仅 1 RPM；429 后必须按 `retry-after` 等待，禁止双重等待 | `provider.py` / `RateLimiter.shared()` |
| P-002 | 长耗时创作 | LLM 调用与 `time.sleep` 必须放进 `asyncio.to_thread()`，否则 uvicorn 单线程假死 | `agent.py` |
| P-003 | 版本冲突 | 服务端版本令牌须为 `"history:facts:events"` 联合计数，前端发 `"0"` 会 409 | `app.py` / `frontend/index.html` |
| P-004 | 图片生成 | `nano-banana-2` 402 `insufficient_credits` 时如实报告，不得伪造媒体 | `tools/gen_tools.py` |
| P-005 | 长视频拼接 | `-c copy` 裸拼接会造成接缝卡顿；必须用显式 `filter_complex` 脚本 | `video/compositor.py` |
| P-006 | 接缝检测 | `check_seams` 恒 PASS 属虚假通过，须真判冻结窗/突变尖峰 | `verify/l3_media.py` |
| P-007 | 状态聚合 | 任一 `UNKNOWN` 不得被聚合为 `PASS` | `core/validate.py` |
| P-008 | 并发测试 | 两个 pytest 进程同时跑会踩踏同一 `data/projects` 与 8000 端口 | 测试执行纪律 |
