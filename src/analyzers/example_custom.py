"""Example Analyzer; auto-discovered because it uses @register."""
from .base import AnalyzerResult, BaseAnalyzer
from .registry import register


# @register
# class ToolCallBurstAnalyzer(BaseAnalyzer):
#     """Flags any step with more than max_calls tool calls."""
#     max_calls = 4

#     async def analyze(self, item):
#         steps = item.get("trajectory", {}).get("steps", []) or []
#         counts = [len(s.get("assistant_content", {}).get("tool_calls", []) or []) for s in steps]
#         peak = max(counts, default=0)
#         return AnalyzerResult(
#             is_badcase=peak > self.max_calls,
#             score=float(peak > self.max_calls),
#             details={"max_tool_calls_in_step": peak, "tool_calls_per_step": counts},
#         )

