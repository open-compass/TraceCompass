"""Phase-5 LLM error analyzers.

The explicit imports register the supported analyzers.  The empty package path
prevents auto-discovery from importing the pre-existing AgentCompass-only
basic_metric_analyzer.py, which has a different runtime dependency.
"""
from .local_recovery_failure import LocalRecoveryFailureAnalyzer
from .memory_following_failure import MemoryFollowingFailureAnalyzer
from .memory_overgeneralization import MemoryOvergeneralizationAnalyzer
from .memory_rationale_erosion import MemoryRationaleErosionAnalyzer
from .missed_read import MissedReadAnalyzer
from .missed_write import MissedWriteAnalyzer
from .pollution import PollutionAnalyzer
from .redundancy import RedundancyAnalyzer
from .state_staleness import StateStalenessAnalyzer
from .state_tracking_failure import StateTrackingFailureAnalyzer
from .tool_feedback_neglect import ToolFeedbackNeglectAnalyzer

__all__ = [
    "LocalRecoveryFailureAnalyzer",
    "MemoryFollowingFailureAnalyzer",
    "MemoryOvergeneralizationAnalyzer",
    "MemoryRationaleErosionAnalyzer",
    "MissedReadAnalyzer",
    "MissedWriteAnalyzer",
    "PollutionAnalyzer",
    "RedundancyAnalyzer",
    "StateStalenessAnalyzer",
    "StateTrackingFailureAnalyzer",
    "ToolFeedbackNeglectAnalyzer",
]

# See module docstring. All supported submodules have already been imported.
__path__ = []
