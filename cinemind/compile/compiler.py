"""提示词编译器：结构化导演材料 → 目标模型可读提示词。

依据：收敛版 §12.1 / §12.2、设计哲学「结构服务于内容」。
纪律：
  - AI 负责把结构化材料写成自然可观察描述，程序保证硬约束一条不丢；
  - 目标模型不支持的能力/参数必须报错或显式告知，禁止静默丢弃（§12.2）；
  - 编译产物是候选，需经 L1/L2 校验后才交付。

追溯：R029 硬约束不丢 / R030 不支持参数报错 / R031 模型档案驱动。
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from typing import Any

from config import capability_supported
from core.truth_state import Project, Scope, Verdict


@dataclass
class CompileResult:
    prompt: str
    constraints_present: dict[str, bool] = field(default_factory=dict)
    warnings: list[str] = field(default_factory=list)
    unsupported: list[str] = field(default_factory=list)
    status: Verdict = Verdict.PASS

    def to_dict(self) -> dict[str, Any]:
        return {
            "prompt": self.prompt,
            "constraints_present": self.constraints_present,
            "warnings": self.warnings,
            "unsupported": self.unsupported,
            "status": self.status.value,
        }


class PromptCompiler:
    """把 Project 的某片段材料编译为目标模型提示词。"""

    def __init__(self, project: Project, profile: dict[str, Any]):
        self.project = project
        self.profile = profile

    def _material(self, facts: list[str] | None = None) -> dict[str, Any]:
        """收集结构化材料：facts / state_in / events / hard_constraints。"""
        selected = set(facts or [])
        selected_facts = [
            f for f in self.project.facts
            if not selected or f.subject in selected
        ]
        return {
            "facts": [
                {"subject": f.subject, "value": f.value, "type": f.type.value,
                 "scope": f.scope.value, "locked": f.locked}
                for f in selected_facts
            ],
            "state_in": self.project.state.model_dump(mode="json") if self.project.state else None,
            "events": [e.model_dump(mode="json") for e in self.project.events],
            "hard_constraints": [
                {"id": c.id, "target": c.target, "rule": c.rule, "type": c.type,
                 "check_method": c.check_method.value}
                for c in self.project.hard_constraints()
            ],
        }

    def _check_model_params(self, wanted: dict[str, Any]) -> list[str]:
        """检查请求的控制能力是否被模型档案支持；unknown 一律不支持。"""
        unsupported = []
        caps = self.profile.get("capabilities", {})
        for cap, needed in wanted.items():
            if needed and caps.get(cap) is not True:
                label = "未确认" if caps.get(cap) is None else "不支持"
                unsupported.append(f"{cap}（模型{label}）")
        return unsupported

    def compile(
        self,
        composed_text: str,
        *,
        facts: list[str] | None = None,
        wanted_capabilities: dict[str, Any] | None = None,
        strict: bool = True,
    ) -> CompileResult:
        """编译：composed_text 是 AI 写好的自然描述；程序做约束覆盖与能力检查。"""
        material = self._material(facts)
        unsupported = self._check_model_params(wanted_capabilities or {})

        # 程序保证：每条硬约束的核心 token 必须在提示词中可见
        present: dict[str, bool] = {}
        missing = []
        for c in material["hard_constraints"]:
            rule = c["rule"]
            target = c["target"]
            # 提取规则中的关键值/目标词做可见性检查（确定性，非 LLM 判断）
            tokens = [target.split(".")[-1]]
            import re
            nums = re.findall(r"[\d.]+", rule)
            tokens.extend(nums)
            hit = all(t in composed_text for t in tokens if t)
            present[c["id"]] = hit
            if not hit:
                missing.append(f"{c['id']}({target}:{rule})")

        warnings = []
        if unsupported:
            warnings.append("以下控制能力目标模型不支持或未确认，未写入提示词：" + "、".join(unsupported))
        # 长度限制检查
        max_len = self.profile.get("prompt", {}).get("max_length")
        if max_len and len(composed_text) > max_len:
            warnings.append(f"提示词长度 {len(composed_text)} 超过模型上限 {max_len}，需压缩")
            if strict:
                return CompileResult(
                    prompt=composed_text, constraints_present=present,
                    warnings=warnings, unsupported=unsupported, status=Verdict.FAIL,
                )

        if missing:
            warnings.append("硬约束未在提示词中完整体现：" + "、".join(missing))
            return CompileResult(
                prompt=composed_text, constraints_present=present,
                warnings=warnings, unsupported=unsupported, status=Verdict.FAIL,
            )

        status = Verdict.RISK if unsupported else Verdict.PASS
        return CompileResult(
            prompt=composed_text, constraints_present=present,
            warnings=warnings, unsupported=unsupported, status=status,
        )

    def compile_from_material(self, *, facts: list[str] | None = None,
                              wanted_capabilities: dict[str, Any] | None = None) -> dict[str, Any]:
        """返回结构化材料，供 AI 据此创作（AI 写作接口分离）。"""
        return self._material(facts)
