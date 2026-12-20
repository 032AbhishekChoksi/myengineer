"""Phase 6 verification subsystem: profile detection, parsers, runner, baselines, tampering."""

from app.verify.baseline import BaselineComparison, compare_baseline
from app.verify.profile import CommandSpec, ProjectProfile, VerifyOverrides, detect_project_profile
from app.verify.tamper import IntegrityFinding, analyze_diff_integrity

__all__ = [
    "BaselineComparison",
    "CommandSpec",
    "IntegrityFinding",
    "ProjectProfile",
    "VerifyOverrides",
    "analyze_diff_integrity",
    "compare_baseline",
    "detect_project_profile",
]
