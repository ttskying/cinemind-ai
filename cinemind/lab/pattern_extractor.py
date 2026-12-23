"""模式提炼：从逆向出的规格中提炼可迁移的结构/逻辑/核心思路。

依据：蓝图 §五 step 5；宪法 §参考学习三层纪律（观察/推断/重建）。
纪律：产出一律为 INFERRED/CREATED 的"重建设计"，不声称还原出原始提示词。
"""

from __future__ import annotations

from typing import Any

from pydantic import BaseModel, Field

from spec.registry import REGISTRY


class Pattern(BaseModel):
    id: str
    kind: str
    structure: str
    logic: str
    core_idea: str
    applicable: list[str] = Field(default_factory=list)
    counter_example: str = ""
    evidence: list[str] = Field(default_factory=list)
    status: str = "INFERRED"      # OBSERVED / INFERRED / CREATED
    craft_ids: list[str] = Field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return self.model_dump(mode="json")


def extract_patterns(spec: Any, observations: list[dict[str, Any]] | None = None) -> list[Pattern]:
    obs = observations or []
    ev = [str(o.get("evidence", o.get("ref", ""))) for o in obs if o]
    out: list[Pattern] = [
        Pattern(
            id="PAT-SKELETON", kind="骨架顺序",
            structure=" > ".join(d.key for d in REGISTRY.definitions()),
            logic="全局参数/风格/人物先锁定，再放时间轴与事件；版式由程序渲染",
            core_idea="生产规格书而非画面描述，格式稳定性来自固定骨架",
            applicable=["所有生成模型", "长视频"], evidence=ev or ["spec/registry.py"],
            status="INFERRED", craft_ids=list(spec.modules.get("craft_ids", [])) if spec.modules else [],
        ),
        Pattern(
            id="PAT-LOCK", kind="锁定语句式",
            structure="IDENTITY LOCK: {identity_lock} | IMMUTABLE: {immutable_fields}",
            logic="身份锁定语逐段复述，immutable_fields 与 locked FACT 一一对应",
            core_idea="把「不换脸」写成可执行的不变量，而非形容词",
            applicable=["人物", "跨段一致性"], evidence=ev or ["M03"],
            status="INFERRED",
        ),
        Pattern(
            id="PAT-CHANGE", kind="变化四元组句式",
            structure="[change_id] 阶段 / 触发 / 载体 / 方向 / 完成方式 / 锚帧",
            logic="每个变化必须写清触发、载体、方向和完成方式，completion 取受控枚举",
            core_idea="杜绝「融化/渐变」，用切换代替形变",
            applicable=["变化", "转场", "长视频衔接"], evidence=ev or ["M09"],
            status="INFERRED",
        ),
        Pattern(
            id="PAT-NEGATIVE", kind="负面词配对",
            structure="RiskPair{risk, positive, negative} 成对产生与校验",
            logic="每个物理风险先用正向动作描述，再用负面词约束一次",
            core_idea="风险写两遍，正向给方向、负向给边界",
            applicable=["物理风险", "负面提示词"], evidence=ev or ["M11"],
            status="INFERRED",
        ),
        Pattern(
            id="PAT-CURVE", kind="曲线绑定",
            structure="emotion_curve / color_temp_curve / music_curve 共 curve_id 与 frame_range",
            logic="三条曲线共享采样点，情绪推进与色温、音乐同步",
            core_idea="杜绝多套时间坐标系，变化只在阶段切换点发生",
            applicable=["长视频", "情绪曲线"], evidence=ev or ["M06,M08,M10"],
            status="INFERRED",
        ),
        Pattern(
            id="PAT-TIMECODE", kind="时间码与帧数等式",
            structure="frames = duration * fps；stage[i].end_frame + 1 == stage[i+1].start_frame",
            logic="帧号由程序计算，时间轴首尾相接，帧数不交给 LLM 决定",
            core_idea="时间轴是唯一主干",
            applicable=["分镜", "长视频"], evidence=ev or ["M01,M07"],
            status="INFERRED",
        ),
    ]
    return out
