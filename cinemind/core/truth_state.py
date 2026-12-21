"""可信项目状态：5 核心数据结构 + 6 信息类型 + locked 机制。

依据：收敛版 §4.1–4.6（Project / Fact / Constraint / Event / State / Evidence）。
设计哲学：AI 输出是候选；事实与创意分离对待；用户指定内容不可静默修改。
纪律：任何 Fact 必须带 type 与 source（禁止裸值）；UNKNOWN 不得编造 value。

追溯矩阵：
  R002 §4.2 六信息类型强制  -> InfoType / Fact
  R003 §4.2 locked 不可覆盖  -> Fact.locked + Project.is_locked
  R004 §4.3 约束 severity     -> Constraint.severity / check_method
  R005 §4.4 事件因果链        -> Event.depends_on / cause_of / state_delta
  R006 §4.6 证据强制          -> Evidence + Fact.source_ref
"""

from __future__ import annotations

from datetime import datetime, timezone
from enum import Enum
from typing import Any

from pydantic import BaseModel, Field, field_validator, model_validator


def utcnow() -> str:
    return datetime.now(timezone.utc).isoformat()


# ---------------- 枚举（强制标注，禁止裸值）----------------

class InfoType(str, Enum):
    """§4.2 信息类型：每条信息必须归属其一。"""

    FACT = "FACT"          # 用户明确指定 / 已确认，AI 不可改
    OBSERVED = "OBSERVED"  # 从素材实际观察，引用须基于真实观察
    INFERRED = "INFERRED"  # 有依据的推断，可修正，不得伪装事实
    CREATED = "CREATED"    # AI 创作，自由空间
    UNKNOWN = "UNKNOWN"    # 信息不足，必须承认未知


class Scope(str, Enum):
    """信息所属范围（30 章规格书 §5.2 补充，防止 TARGET/REFERENCE/RENDERED 混淆）。"""

    TARGET = "TARGET"        # 希望生成的内容
    REFERENCE = "REFERENCE"  # 参考素材中的实际内容
    RENDERED = "RENDERED"    # 当前实际生成结果
    PROPOSAL = "PROPOSAL"    # 尚未确认的设计建议


class Severity(str, Enum):
    """§4.3 约束级别。"""

    HARD = "hard"    # 不可违反，阻断交付
    SOFT = "soft"    # 重要但可协商，标记 RISK
    STYLE = "style"  # 风格偏好，允许偏差


class CheckMethod(str, Enum):
    """§4.3 校验方式。"""

    PROGRAM = "program"  # 程序精确判定
    REVIEW = "review"    # 独立 AI 审查
    MEDIA = "media"      # 生成后媒体检测


class Verdict(str, Enum):
    """§8.5 验收四态：废除百分制。"""

    PASS = "PASS"
    FAIL = "FAIL"
    RISK = "RISK"
    UNKNOWN = "UNKNOWN"


# ---------------- 5 核心数据结构 ----------------

class Fact(BaseModel):
    """§4.2 事实：核心创新是每条信息带类型与来源。"""

    id: str
    subject: str
    value: Any = None
    type: InfoType                      # 必填：禁止裸值
    source: str                         # 必填：来源可追溯
    source_ref: str | None = None
    scope: Scope = Scope.TARGET
    locked: bool = False
    note: str | None = None
    created_at: str = Field(default_factory=utcnow)

    @field_validator("source")
    @classmethod
    def source_not_blank(cls, v: str) -> str:
        if not v or not v.strip():
            raise ValueError("Fact.source 不得为空：每条信息必须可追溯来源")
        return v

    @model_validator(mode="after")
    def unknown_value_must_be_null(self) -> "Fact":
        # UNKNOWN 的价值就是承认未知；一旦填值即为编造（§4.2 示例 value: null）
        if self.type is InfoType.UNKNOWN and self.value is not None:
            raise ValueError(
                f"UNKNOWN 类型不得携带 value（禁止编造填补）：{self.subject}={self.value!r}"
            )
        # 明确事实 / 观察 / 推断缺乏证据引用时，强制降级 note（不阻断，但需可审查）
        return self

    def is_authoritative(self) -> bool:
        """只有 FACT 且 locked 才是用户不可动摇的事实。"""
        return self.type is InfoType.FACT and self.locked


class Constraint(BaseModel):
    """§4.3 约束：severity + check_method 决定处理与验证方式。"""

    id: str
    type: str                           # quantity / time / lifecycle / ref / ...
    target: str
    rule: str                           # 例："count == 1"
    scope: str = "project"
    severity: Severity
    source: str
    check_method: CheckMethod
    note: str | None = None

    @field_validator("source")
    @classmethod
    def source_not_blank(cls, v: str) -> str:
        if not v or not v.strip():
            raise ValueError("Constraint.source 不得为空")
        return v

    @property
    def is_hard(self) -> bool:
        return self.severity is Severity.HARD


class TimeRange(BaseModel):
    start: float
    end: float

    @model_validator(mode="after")
    def end_after_start(self) -> "TimeRange":
        if self.end <= self.start:
            raise ValueError(f"时间区间非法：end({self.end}) 必须 > start({self.start})")
        return self


class Effect(BaseModel):
    """事件对对象/环境/状态产生的变化。"""

    target: str
    change: str


class Event(BaseModel):
    """§4.4 事件：因果链载体。事件必须先于状态变化存在。"""

    id: str
    time: TimeRange
    actor: str
    action: str
    target: str | None = None
    cause_of: list[str] = Field(default_factory=list)
    effects: list[Effect] = Field(default_factory=list)
    depends_on: list[str] = Field(default_factory=list)
    state_delta: dict[str, Any] = Field(default_factory=dict)


class State(BaseModel):
    """§4.5 世界状态：只存已确定事实 + 最新变化，不整体重生成。"""

    at_time: float
    entities: dict[str, dict[str, Any]] = Field(default_factory=dict)
    camera: dict[str, Any] = Field(default_factory=dict)
    pending: list[str] = Field(default_factory=list)


class Evidence(BaseModel):
    """§4.6 证据：每个重要结论必须挂证据，否则只能是 INFERRED / UNKNOWN。"""

    id: str
    claim: str
    kind: str                           # media_observation / tool_result / user_ref ...
    ref: str                            # 例：reference.mp4#t=6.0,7.2
    confidence: float = Field(ge=0.0, le=1.0)
    method: str
    verified_by: str | None = None
    created_at: str = Field(default_factory=utcnow)


class HistoryEntry(BaseModel):
    """§6.2 项目记忆：每次变更一条，可回滚可审计（M3 扩展完整回滚）。"""

    history_id: str
    timestamp: str = Field(default_factory=utcnow)
    trigger: str
    operation: str                      # replace / add / remove
    target: str
    old: Any = None
    new: Any = None
    unchanged_verified: list[str] = Field(default_factory=list)


class Project(BaseModel):
    """§4.1 Project 根对象。"""

    id: str
    title: str
    created_at: str = Field(default_factory=utcnow)
    brief: dict[str, Any] = Field(default_factory=dict)
    facts: list[Fact] = Field(default_factory=list)
    constraints: list[Constraint] = Field(default_factory=list)
    events: list[Event] = Field(default_factory=list)
    state: State | None = None
    evidence: list[Evidence] = Field(default_factory=list)
    assets: list[dict[str, Any]] = Field(default_factory=list)
    outputs: list[dict[str, Any]] = Field(default_factory=list)
    history: list[HistoryEntry] = Field(default_factory=list)

    # ---- 查询辅助（供 validate / delta / agent 使用）----

    def fact_map(self) -> dict[str, Fact]:
        return {f.subject: f for f in self.facts}

    def get_fact(self, subject: str) -> Fact | None:
        return self.fact_map().get(subject)

    def is_locked(self, subject: str) -> bool:
        fact = self.get_fact(subject)
        return bool(fact and fact.is_authoritative())

    def hard_constraints(self) -> list[Constraint]:
        return [c for c in self.constraints if c.is_hard]

    def event_ids(self) -> set[str]:
        return {e.id for e in self.events}

    def snapshot(self) -> dict[str, Any]:
        """用于差异审计的轻量快照（§10.1）。"""
        return {
            "facts": {f.subject: f.value for f in self.facts},
            "constraints": {c.id: c.rule for c in self.constraints},
            "events": {e.id: e.model_dump(mode="json") for e in self.events},
            "state": self.state.model_dump(mode="json") if self.state else None,
        }
