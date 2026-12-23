"""复刻实验室与回归案例集。"""

from lab.reference_lab import ReferenceLab, PATTERNS_PATH
from lab.pattern_extractor import Pattern, extract_patterns
from lab.structure_check import check_reference_structure
from lab.rule_injector import build_rules_block, inject_into_messages, load_validated_patterns
from lab.regression import run_regression

__all__ = ["ReferenceLab", "PATTERNS_PATH", "Pattern", "extract_patterns",
           "check_reference_structure", "build_rules_block", "inject_into_messages",
           "load_validated_patterns", "run_regression"]
