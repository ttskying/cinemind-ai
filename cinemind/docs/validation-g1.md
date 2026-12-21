# 验证记录 G1（M1 地基）

> 依据：执行规范 §3.6 验证记录留痕。

| 项 | 内容 |
|---|---|
| 测试日期 | 2026-12-21 |
| 软件版本 | M1 地基（G1 候选） |
| 模型名称及版本 | hy4-flash-free（腾讯混元 Hy，OpenAI 兼容） |
| 模型参数 | temperature=0.2/0.3；max_tokens=60~200；json_mode 测试用 |
| Python | 3.13.14 / pydantic 2.14.4 / pytest 9.2.0 |
| 是否真实调用外部模型 | 是（provider JSON 模式 1 次 + Agent E2E 1 次） |

## 验证项与结果

| 验证项 | 预期 | 实际 | 通过 |
|---|---|---|---|
| 数据结构守卫（UNKNOWN 禁 value / 空 source / 非法时间） | 拒绝 | 全部拒绝 | ✅ |
| 增量变更 locked 守卫 | 非用户改 locked 被拒 | LockedFactViolation | ✅ |
| 植入错误 #1–8,10,12（11 项含正常样本） | 全部检出、无误报 | 11 passed | ✅ |
| 正常样本 L1 十项 | 全 PASS | PASS，0 failures | ✅ |
| 真实模型 JSON 模式 | 返回纯 JSON 并解析 | `{"ok":true}` → dict | ✅ |
| Agent 端到端（真实 LLM + L1 + 四态） | PASS 且附诚实声明 | status=PASS, 10 checks, honest_note 存在 | ✅ |
| 工具注册 | 6 工具可注入 OpenAI tools | 6 个已注册 | ✅ |
| 密钥管理 | 仅 .env，无硬编码 | Settings 从环境读取 | ✅ |
| 模型能力判定 | unknown/非 true 按不支持 | capability_supported 通过 | ✅ |

## 失败与修复记录

| 问题 | 原因 | 修复 |
|---|---|---|
| config.py 与 config/ 包同名冲突 | Python 优先加载包 | 配置逻辑迁入 `config/__init__.py`，删除 config.py |
| registry.py walrus 误用为装饰器 | 笔误 | 删除占位代码 |
| Candidate 缺 text 字段 | agent 传 text 时 Pydantic 报错 | 补 `text: str = ""` |

## 设计条款号

全部验证项对应收敛版 §4/§7/§8/§10/§13/§17；见 `traceability-matrix.md`。

## 结论

**G1 准出条件满足。** M1 地基可进入 M2 大脑阶段。
诚实声明：本阶段 L2 独立审查与 L3 媒体验证尚未接入（M2/M4），
当前交付均为方案级校验，不得宣称成片效果已验证。
