"""12 模块生成规格书（ProductionSpec v1）。

依据：CineMind-Audit/22-画面精细度提升与生产规格书架构蓝图.md §二。
纪律：
  - 规格书是结构化对象，提示词是它的确定性渲染产物（LLM 只填语义槽位）；
  - 帧数由程序计算，LLM 不得决定（declared_frames 仅用于一致性审计）；
  - 变化必须是四元组且 completion 为受控枚举；
  - 风险必须正向动作 + 负面词成对；
  - 情绪/色温/音乐三条曲线共享 curve_id 与 frame_range；
  - 模块字段可为 None，以便规格门禁能判定"模块缺失"而非抛解析异常。
"""

from __future__ import annotations

from typing import Any

from pydantic import BaseModel, Field


SPEC_VERSION = "1.0"
CRAFT_VERSION = "0.1"
DIALECT_VERSION = "1.0"

# 受控完成方式：禁止 morph/melt/fade_into 等不受控形变（蓝图 §二）
ALLOWED_COMPLETIONS = {
    "cut", "swap", "match_cut", "motion_continue",
    "identity_ref", "exposure_match", "xfade",
}
FORBIDDEN_COMPLETIONS = {"morph", "melt", "dissolve_into", "blend", "渐变", "融化"}


# ---------------- 通用构件 ----------------

class Curve(BaseModel):
    """绑定曲线的公共载体：三条曲线共用 curve_id 与 frame_range 采样。"""

    curve_id: str = "main"
    start_frame: int = 0
    end_frame: int = 0
    points: list[dict[str, Any]] = Field(default_factory=list)

    @property
    def frame_range(self) -> tuple[int, int]:
        return (self.start_frame, self.end_frame)


class Change(BaseModel):
    """变化四元组：trigger / carrier / direction / completion。"""

    change_id: str
    stage_id: str = ""
    trigger: str = ""
    carrier: str = ""
    direction: str = ""
    completion: str = "cut"
    anchor_frames: list[int] = Field(default_factory=list)
    overlap_frames: int = 0


class RiskPair(BaseModel):
    """物理风险双写：正向动作 + 负面词，成对产生与校验。"""

    risk_id: str
    stage_id: str = ""
    risk: str = ""
    positive: str = ""
    negative: str = ""


class Stage(BaseModel):
    """时间轴唯一主干上的阶段；首尾相接由程序校验，镜头语法挂到阶段形成分镜表。"""

    shot_id: str
    start_frame: int
    end_frame: int
    beat: str = ""
    event_ids: list[str] = Field(default_factory=list)
    shot_function: str = ""                     # establish / advance / turn / close
    shot_cue: dict[str, Any] = Field(default_factory=dict)  # 逐阶段镜头与光位调度
    weight: float = 1.0                         # 叙事权重（阶段时长分配依据，程序可重算）
    hold_frames: int = 0                        # 本阶段至少保留的定格帧（收束/转折呼吸）
    duration_reason: str = ""                   # 时长决策理由（可审计）

    @property
    def start_sec(self) -> float:
        raise NotImplementedError("由 ProductionSpec.stage_seconds() 依 fps 计算")


# ---------------- M01–M12 ----------------

class ProductionParams(BaseModel):
    """M01 生成参数。frames 只允许由程序计算。"""

    duration: float = Field(default=10.0, gt=0)
    fps: float = Field(default=24.0, gt=0)
    aspect: str = "9:16"
    resolution: str = "1080x1920"
    seed: int | None = None
    model: str = "nano-banana-2"
    language: str = "zh"
    global_negative: str = ""
    declared_frames: int | None = None  # LLM 若自填帧数，仅用于门禁一致性判定

    @property
    def frames(self) -> int:
        """帧数 = 秒数 × 帧率（程序计算，LLM 不得覆盖）。"""
        return int(round(self.duration * self.fps))


class StyleBible(BaseModel):
    """M02 风格与世界锁定。"""

    medium: str = ""
    film_stock: str = ""
    color_science: str = ""
    era: str = ""
    locale: str = ""
    texture: str = ""
    style_lock_phrase: str = ""


class Character(BaseModel):
    """M03 人物与身份锁定 + 差异轴（身份锁防换脸，差异轴防脸谱化）。"""

    char_id: str
    face: str = ""
    hair: str = ""
    wardrobe: str = ""
    props: list[str] = Field(default_factory=list)
    ref_anchor: str = ""
    identity_lock: str = ""
    immutable_fields: list[str] = Field(default_factory=list)
    # 六条可观察行为差异轴：均须落成动作/节奏/视线/触发条件，禁止抽象形容词
    temperament: str = ""         # 气质基调（起势顺序与幅度）
    behavior_baseline: str = ""   # 行为基线（呼吸/重心/手部）
    speech_rhythm: str = ""       # 说话节奏（句长/停顿/尾音）
    habit_gesture: str = ""       # 习惯动作（频次上限）
    emotion_trigger: str = ""     # 情绪触发点（明确条件）
    relation_stance: str = ""     # 关系位势（高度/角度/轮次）
    trait_ids: list[str] = Field(default_factory=list)  # 命中的工艺项 ID，供门禁追溯


class CharacterBible(BaseModel):
    characters: list[Character] = Field(default_factory=list)


class ArtDirection(BaseModel):
    """M04 美术与画面。"""

    space: str = ""
    set_dressing: str = ""
    material: str = ""
    weather: str = ""
    palette: str = ""
    color_script: str = ""


class CameraSpec(BaseModel):
    """M05 摄影规格与构图（景别/角度/焦段/运镜/构图为字段级必填）。"""

    shot_size: str = ""
    angle: str = ""
    focal: str = ""
    position: str = ""
    movement: str = ""
    depth_of_field: str = ""
    exposure: str = ""
    composition_rule: str = ""
    framing: str = ""


class LightingSpec(BaseModel):
    """M06 灯光规格（含色温曲线）。"""

    source: str = ""
    direction: str = ""
    color_temp_curve: Curve = Field(default_factory=Curve)
    ratio: str = ""
    change_over_time: str = ""


class Timeline(BaseModel):
    """M07 时间轴主干：阶段首尾相接，事件挂载到阶段。"""

    stages: list[Stage] = Field(default_factory=list)
    events: list[dict[str, Any]] = Field(default_factory=list)


class Performance(BaseModel):
    """M08 单阶段表演/微表情/台词（绑定到具体角色，避免全员共用表情）。"""

    stage_id: str
    character_id: str = ""
    trigger: str = ""
    expression: str = ""
    micro_expression: str = ""
    gaze: str = ""
    gesture: str = ""
    line: str = ""
    lip_sync: str = ""
    entry_state: str = ""   # 入镜状态：位置/朝向/姿态，跨段连续
    exit_state: str = ""    # 出镜状态：位置/朝向/姿态，作为下段起点
    expression_ids: list[str] = Field(default_factory=list)  # 表演/微表情工艺项追溯
    dialogue_style: str = ""   # 台词工艺（D-001 等）
    speech_frames: list[int] = Field(default_factory=list)  # 本阶段说话区间 [起帧, 止帧]
    breath_after: str = ""     # 句间气口说明（时长/位置）


class PerformanceSpec(BaseModel):
    performances: list[Performance] = Field(default_factory=list)
    emotion_curve: Curve = Field(default_factory=Curve)


class TransitionSpec(BaseModel):
    """M09 变化与转场。"""

    changes: list[Change] = Field(default_factory=list)
    overlap_frames: int = 0


class AudioSpec(BaseModel):
    """M10 声音与音乐（与情绪/色温共曲线）。"""

    music_curve: Curve = Field(default_factory=Curve)
    sfx_cues: list[dict[str, Any]] = Field(default_factory=list)
    beat_sync: str = ""
    ambient_bed: str = ""              # 环境底噪/室内空气声连续性描述
    ambient_continuous: bool = True    # 跨段底噪是否连续（接缝不重置/不静音）
    dialogue_cues: list[dict[str, Any]] = Field(default_factory=list)  # 对白/旁白时间点
    loudness_target: str = ""          # 响度目标（如 -14 LUFS，未测不虚构）


class NegativeSpec(BaseModel):
    """M11 负面约束双写。"""

    pairs: list[RiskPair] = Field(default_factory=list)


class AcceptanceSpec(BaseModel):
    """M12 验收与证据。"""

    program_checks: list[str] = Field(default_factory=list)
    visual_checks: list[str] = Field(default_factory=list)
    evidence_frames: list[str] = Field(default_factory=list)
    verdict: str = "UNKNOWN"


# ---------------- 根对象 ----------------

class ProductionSpec(BaseModel):
    """固定 12 模块骨架 + 可插拔 modules。

    模块字段允许 None，以便 Spec Gate 能给出"模块缺失"的 FAIL 结论，
    而不是在解析阶段抛异常（审核审计要求结论可判定、可追溯）。
    """

    spec_version: str = SPEC_VERSION
    craft_version: str = CRAFT_VERSION
    dialect_version: str = DIALECT_VERSION
    project_id: str = ""
    title: str = ""
    brief: str = ""

    params: ProductionParams | None = None
    style: StyleBible | None = None
    characters: CharacterBible | None = None
    art: ArtDirection | None = None
    camera: CameraSpec | None = None
    lighting: LightingSpec | None = None
    timeline: Timeline | None = None
    performance: PerformanceSpec | None = None
    transitions: TransitionSpec | None = None
    audio: AudioSpec | None = None
    negatives: NegativeSpec | None = None
    acceptance: AcceptanceSpec | None = None

    modules: dict[str, Any] = Field(default_factory=dict)  # 第 13+ 模块可插拔

    def module_map(self) -> dict[str, BaseModel | None]:
        out: dict[str, BaseModel | None] = {}
        for name in MODULE_FIELDS:
            out[name] = getattr(self, MODULE_FIELDS[name])
        return out

    def stage_seconds(self, stage: Stage) -> tuple[float, float]:
        """按 fps 从帧号推算秒数，避免两套时间坐标系。"""
        fps = self.params.fps if self.params else 24.0
        return (stage.start_frame / fps, (stage.end_frame + 1) / fps)

    def curve_ids(self) -> dict[str, str | None]:
        return {
            "color_temp": self.lighting.color_temp_curve.curve_id if self.lighting else None,
            "emotion": self.performance.emotion_curve.curve_id if self.performance else None,
            "music": self.audio.music_curve.curve_id if self.audio else None,
        }


MODULE_FIELDS: dict[str, str] = {
    "M01": "params", "M02": "style", "M03": "characters", "M04": "art",
    "M05": "camera", "M06": "lighting", "M07": "timeline", "M08": "performance",
    "M09": "transitions", "M10": "audio", "M11": "negatives", "M12": "acceptance",
}


def empty_spec(duration: float = 10.0, fps: float = 24.0) -> ProductionSpec:
    """构造仅含 M01 的空白规格（供编排器填槽 / 测试注入缺失模块）。"""
    return ProductionSpec(params=ProductionParams(duration=duration, fps=fps))
