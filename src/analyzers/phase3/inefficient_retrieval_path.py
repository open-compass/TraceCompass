"""Inefficient Retrieval Paths trajectory analyzer."""
from __future__ import annotations

from ..error_spec import ErrorSpec, RouteRule, SpecAnalyzer
from ..registry import register

SPEC = ErrorSpec(
    error_id="inefficient_retrieval_path",
    name_en="Inefficient Retrieval Paths",
    name_zh="检索路径低效",
    interaction="env — model",
    fault_side="model",
    scope="step",
    phase="3 Information Perception & Processing",
    ability="Information Seeking / Navigation",
    definition=(
        "The model's retrieval or navigation does not converge: it re-issues near-identical queries, "
        "revisits the same unhelpful sources, or loops without reformulating on the basis of what the "
        "previous results already showed."
    ),
    positive_evidence=(
        "The target step repeats a materially equivalent query or navigation action.",
        "Earlier results already showed that this direction does not yield the needed information.",
        "No reformulation or new constraint distinguishes the repeat.",
    ),
    exclusions=(
        "Reformulated queries that add or drop constraints in a purposeful way.",
        "Pagination or breadth expansion that yields new material.",
        "Repetition of non-retrieval actions; prefer a State Tracking Failure type.",
    ),
    closest_alternatives=("Context Following Failure (State Tracking Failure)", "Late Termination"),
    required_inputs=(
        "The chronological query or navigation sequence with their results.",
        "The repeated action and evidence that it added no new information.",
    ),
    route=RouteRule(requires=("retrieval",), boosts=("repeated_actions", "long_trajectory")),
)


@register
class InefficientRetrievalPathAnalyzer(SpecAnalyzer):
    """Detect Inefficient Retrieval Paths at every supported trajectory location."""

    spec = SPEC
