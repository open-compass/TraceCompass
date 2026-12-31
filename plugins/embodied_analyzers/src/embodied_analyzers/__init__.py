"""Embodied RUA TraceCompass plugin (Direct-Action + Code-as-Policy).

Load with:
    trajectory-analyzer <attempts> --plugin embodied_analyzers ...
"""
from __future__ import annotations

from .deterministic import (
    EmbodiedActionProtocolOrBudgetFailureAnalyzer,
    EmbodiedContactStallLoopAnalyzer,
    EmbodiedCotActionMismatchAnalyzer,
    EmbodiedCotReasoningDegeneracyAnalyzer,
    EmbodiedExecutionBudgetOrFinalizationFailureAnalyzer,
    EmbodiedHarnessContextCollapseAnalyzer,
    EmbodiedKinematicDivergenceAnalyzer,
    select_vlm_keyframes,
)
from .llm_specs import (
    EmbodiedAffordanceMechanismErrorAnalyzer,
    EmbodiedCodeControlDefectAnalyzer,
    EmbodiedCoordinateFrameErrorAnalyzer,
    EmbodiedGraspStrategyStagnationAnalyzer,
    EmbodiedPhysicalPreconditionErrorAnalyzer,
)
from .vlm_specs import (
    EmbodiedSceneCompletionHallucinationAnalyzer,
    EmbodiedVisualGroundingErrorAnalyzer,
)

EMBODIED_ANALYZER_IDS: tuple[str, ...] = (
    "embodied_cot_action_mismatch",
    "embodied_contact_stall_loop",
    "embodied_kinematic_divergence",
    "embodied_action_protocol_or_budget_failure",
    "embodied_execution_budget_or_finalization_failure",
    "embodied_harness_context_collapse",
    "embodied_cot_reasoning_degeneracy",
    "embodied_coordinate_frame_error",
    "embodied_grasp_strategy_stagnation",
    "embodied_physical_precondition_error",
    "embodied_code_control_defect",
    "embodied_affordance_mechanism_error",
    "embodied_visual_grounding_error",
    "embodied_scene_completion_hallucination",
)

__all__ = [
    "EMBODIED_ANALYZER_IDS",
    "EmbodiedCotActionMismatchAnalyzer",
    "EmbodiedContactStallLoopAnalyzer",
    "EmbodiedKinematicDivergenceAnalyzer",
    "EmbodiedActionProtocolOrBudgetFailureAnalyzer",
    "EmbodiedExecutionBudgetOrFinalizationFailureAnalyzer",
    "EmbodiedHarnessContextCollapseAnalyzer",
    "EmbodiedCotReasoningDegeneracyAnalyzer",
    "EmbodiedCoordinateFrameErrorAnalyzer",
    "EmbodiedGraspStrategyStagnationAnalyzer",
    "EmbodiedPhysicalPreconditionErrorAnalyzer",
    "EmbodiedCodeControlDefectAnalyzer",
    "EmbodiedAffordanceMechanismErrorAnalyzer",
    "EmbodiedVisualGroundingErrorAnalyzer",
    "EmbodiedSceneCompletionHallucinationAnalyzer",
    "select_vlm_keyframes",
]
