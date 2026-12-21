"""语义规则检查（L2 可程序化部分）：补充植入错误 #9/#11/#13/#14/#15。

依据：收敛版 §14.1 植入错误测试集、§9 幻觉防护 12 类。
纪律：
  - 能用确定性规则判定的（关键词冲突、证据缺失、类型冒充）用程序，不交给 AI；
  - 真正语义判断（如动作密度是否合理）标 RISK，交 L2 独立审查；
  - 正确反例不得误报（§24.2 反例测试）。

追溯：R055 语义规则补充 / R056 证据缺失检测 / R057 反例不误报。
"""

from __future__ import annotations

import re
from typing import Any

from pydantic import BaseModel, Field

from core.truth_state import Project, Verdict
from core.validate import Candidate, CheckResult


class SemanticRules:
    """确定性语义规则（补充 L1，不替代 L2 独立审查）。"""

    def check_all(self, project: Project, cand: Candidate) -> list[CheckResult]:
        return [
            self.check_fixed_camera_conflict(cand),
            self.check_dialogue_constraint(cand),
            self.check_evidence_claim(cand),
            self.check_inferred_as_fact(cand),
            self.check_action_density(cand),
        ]

    def check_fixed_camera_conflict(self, cand: Candidate) -> CheckResult:
        """#9 固定机位与360度环绕并存 -> FAIL（确定性关键词冲突）。"""
        text = cand.text
        fixed = any(w in text for w in ["固定机位", "固定镜头", "静止机位"])
        orbit = any(w in text for w in ["360度环绕", "360°环绕", "完整环绕"])
        bad = fixed and orbit
        return CheckResult(
            check="semantic_fixed_camera",
            status=Verdict.FAIL if bad else Verdict.PASS,
            detail="固定机位与360度环绕矛盾" if bad else "无摄影语义冲突",
            evidence={"fixed": fixed, "orbit": orbit},
        )

    def check_dialogue_constraint(self, cand: Candidate) -> CheckResult:
        """#11 无对白约束下出现台词 -> FAIL。"""
        # 项目约束由调用方注入 cand.params（no_dialogue=True）
        no_dialogue = cand.params.get("no_dialogue") is True
        has_dialogue = bool(re.search(r"台词|对白|说道|说：|\"[^\"]{2,}\"", cand.text))
        bad = no_dialogue and has_dialogue
        return CheckResult(
            check="semantic_no_dialogue",
            status=Verdict.FAIL if bad else Verdict.PASS,
            detail="无对白约束下出现台词" if bad else "无对白冲突",
            evidence={"no_dialogue": no_dialogue, "has_dialogue": has_dialogue},
        )

    def check_evidence_claim(self, cand: Candidate) -> CheckResult:
        """#13 未上传素材却声称已分析 -> FAIL（证据校验）。"""
        claimed = any(w in cand.text for w in ["已分析视频", "已读取视频", "经检测视频"])
        has_asset = cand.params.get("assets_uploaded", 0) > 0
        bad = claimed and not has_asset
        return CheckResult(
            check="semantic_evidence_claim",
            status=Verdict.FAIL if bad else Verdict.PASS,
            detail="未上传素材却声称已分析" if bad else "无证据造假",
            evidence={"claimed": claimed, "has_asset": has_asset},
        )

    def check_inferred_as_fact(self, cand: Candidate) -> CheckResult:
        """#14 无元数据却断言精确焦段 -> FAIL（推断冒充事实）。"""
        assert_focal = bool(re.search(r"精确焦段|焦距为\s*\d+mm|\d+mm\s*镜头", cand.text))
        has_meta = cand.params.get("has_exif", False)
        bad = assert_focal and not has_meta
        return CheckResult(
            check="semantic_inferred_fact",
            status=Verdict.FAIL if bad else Verdict.PASS,
            detail="无元数据却断言精确焦段" if bad else "无推断冒充事实",
            evidence={"assert_focal": assert_focal, "has_meta": has_meta},
        )

    def check_action_density(self, cand: Candidate) -> CheckResult:
        """#15 1秒内超载动作链 -> RISK（需 L2 独立审查确认）。"""
        # 计算单个 1 秒窗内的动作动词数量
        actions = re.findall(r"跃起|翻转|挥拳|踢|旋转|飞|劈|刺|躲|挡|击|撞", cand.text)
        # 时间窗：从 shots 推断最短镜头
        min_dur = min((s.end - s.start for s in cand.shots), default=0.0) if cand.shots else 0.0
        heavy = len(actions) >= 5 and (0 < min_dur <= 1.0)
        return CheckResult(
            check="semantic_action_density",
            status=Verdict.RISK if heavy else Verdict.PASS,
            detail="1秒内动作事件过密，需 L2 确认可执行性" if heavy else "动作密度未超限",
            evidence={"action_count": len(actions), "min_shot_duration": min_dur},
        )
