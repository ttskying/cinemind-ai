"""范式规则注入器：把已验证 Pattern 与已晋级工艺项注入 Agent 上下文。

依据：用户诊断「范式库：确定性结构体检 + LLM 三层逆向 + 规则注入 Agent」。
纪律：
  - 只注入 validated / promoted 状态的规则，候选/未验证的模式不得生效；
  - 注入内容带来源与证据，可追溯；不注入即明确标注，不伪造"已学习"；
  - 规则只约束结构与工艺选择，不覆盖 locked FACT 与四态结论。
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from craft import LIBRARY, FEEDBACK_PATH
from lab.pattern_extractor import Pattern

PATTERNS_PATH = Path(__file__).resolve().parent / "patterns.json"


def load_validated_patterns(path: Path | None = None) -> list[dict[str, Any]]:
    p = path or PATTERNS_PATH
    if not p.exists():
        return []
    data = json.loads(p.read_text(encoding="utf-8"))
    return [v for v in data.get("patterns", {}).values()
            if v.get("state") == "validated"]


def load_promoted_craft() -> list[dict[str, Any]]:
    if not FEEDBACK_PATH.exists():
        return []
    data = json.loads(FEEDBACK_PATH.read_text(encoding="utf-8"))
    return [{"item_id": cid, "mean_score": rec.get("mean_score"),
             "hits": rec.get("hits"), "state": rec.get("state")}
            for cid, rec in data.get("records", {}).items()
            if rec.get("state") == "promoted"]


def build_rules_block() -> str:
    """生成注入到 Agent 系统消息的确定性规则块；无已验证规则时返回空串。"""
    patterns = load_validated_patterns()
    promoted = load_promoted_craft()
    if not patterns and not promoted:
        return ""
    lines = ["【已验证范式规则（迁移测试验证，非 L3 画面验证；优先级低于 locked FACT）】"]
    for pat in patterns:
        lines.append(f"- {pat.get('id')}（{pat.get('kind')}）：{pat.get('core_idea')}；"
                     f"结构={pat.get('structure')}；证据={','.join(pat.get('evidence', [])[:2])}")
    for rec in promoted:
        it = LIBRARY.get(rec["item_id"])
        if it:
            lines.append(f"- 工艺晋级 {it.id}（平均分 {rec['mean_score']}，命中 {rec['hits']} 次）：{it.zh}")
    return "\n".join(lines)


def inject_into_messages(messages: list[dict[str, Any]]) -> dict[str, Any]:
    """把规则块注入系统消息（只注入一次，幂等）。"""
    block = build_rules_block()
    if not block:
        return {"injected": False, "patterns": 0, "promoted": 0}
    system = next((m for m in messages if m.get("role") == "system"), None)
    if system is None:
        system = {"role": "system", "content": ""}
        messages.insert(0, system)
    if block in system["content"]:
        return {"injected": True, "patterns": len(load_validated_patterns()),
                "promoted": len(load_promoted_craft()), "idempotent": True}
    system["content"] = system["content"].rstrip() + "\n\n" + block
    return {"injected": True, "patterns": len(load_validated_patterns()),
            "promoted": len(load_promoted_craft())}
