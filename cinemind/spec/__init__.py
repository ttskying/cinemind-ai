"""生成规格层：ProductionSpec / ModuleRegistry / Orchestrator / CraftLoader。"""

from spec.schema import (
    ALLOWED_COMPLETIONS, FORBIDDEN_COMPLETIONS, CRAFT_VERSION, DIALECT_VERSION,
    SPEC_VERSION, MODULE_FIELDS, AcceptanceSpec, ArtDirection, AudioSpec, CameraSpec,
    Change, Character, CharacterBible, Curve, LightingSpec, NegativeSpec,
    Performance, PerformanceSpec, ProductionParams, ProductionSpec, RiskPair,
    Stage, StyleBible, Timeline, TransitionSpec, empty_spec,
)
from spec.registry import ModuleDefinition, ModuleRegistry, REGISTRY

__all__ = [
    "ALLOWED_COMPLETIONS", "FORBIDDEN_COMPLETIONS", "CRAFT_VERSION", "DIALECT_VERSION",
    "SPEC_VERSION", "MODULE_FIELDS", "AcceptanceSpec", "ArtDirection", "AudioSpec",
    "CameraSpec", "Change", "Character", "CharacterBible", "Curve", "LightingSpec",
    "NegativeSpec", "Performance", "PerformanceSpec", "ProductionParams",
    "ProductionSpec", "RiskPair", "Stage", "StyleBible", "Timeline", "TransitionSpec",
    "empty_spec", "ModuleDefinition", "ModuleRegistry", "REGISTRY",
]
