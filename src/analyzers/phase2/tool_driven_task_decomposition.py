"""Tool-Driven Task Decomposition trajectory analyzer."""
from __future__ import annotations

from ..error_spec import ErrorSpec, RouteRule, SpecAnalyzer
from ..registry import register

SPEC = ErrorSpec(
    error_id="tool_driven_task_decomposition",
    name_en="Tool-Driven Task Decomposition",
    name_zh="工具驱动的任务分解",
    interaction="owner — model",
    fault_side="model",
    scope="step",
    phase="2 Planning & Control",
    ability="Global Planning",
    definition=(
        "The model decomposes or sequences the task according to which tools the harness exposes rather "
        "than according to the causal or subgoal structure of the owner's objective."
    ),
    positive_evidence=(
        "The target step states a plan or decomposition organized around available tools.",
        "Subproblems exist mainly because a matching tool exists, not because the goal requires them.",
        "A goal-driven decomposition was available from the same context.",
    ),
    exclusions=(
        "Plans that mention tools while each tool remains subordinate to a goal-driven subproblem.",
        "Single-tool tasks where the tool boundary and the goal boundary coincide.",
        "Excess stages driven by perceived complexity rather than by tool inventory; prefer Overplanning.",
    ),
    closest_alternatives=("Overplanning", "Tool Availability Bias", "Solution Space Collapse"),
    required_inputs=(
        "The owner's objective and its natural subgoal structure.",
        "The declared plan or observable action sequence and the exposed tool inventory.",
    ),
    route=RouteRule(base=0.3, any_of=("tool_declarations", "tool_calls"), boosts=("reasoning", "multi_step")),
)


@register
class ToolDrivenTaskDecompositionAnalyzer(SpecAnalyzer):
    """Detect Tool-Driven Task Decomposition at every supported trajectory location."""

    spec = SPEC