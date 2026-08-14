"""Shared constants for the SFA agent pipeline."""

from api.config import settings
from api.constants import GraphType

STOPPED_ANSWER = "Generation stopped by user."
STOPPED_EVENT = "stopped"

# Overall cap for one pipeline run (M13). Per-call timeouts are 60s; without a
# total deadline an ANALYSIS run could burn 30+ minutes and hold the SSE stream.
PIPELINE_TIMEOUT_SECONDS = settings.SFA_PIPELINE_TIMEOUT_SECONDS

# Chart-type groupings used to route each chart_type to the right builder and
# to guardrail graph generation. Single source of truth lives on GraphType in
# api/constants.py; these aliases keep graph.py imports stable.
AXES_TYPES = GraphType.AXES_TYPES
PIE_LIKE = GraphType.PIE_LIKE
X2_SUPPORT = GraphType.X2_SUPPORT
COMPARISON = GraphType.COMPARISON
OHLC_TYPES = GraphType.OHLC_TYPES
SIZE_TYPES = GraphType.SIZE_TYPES
BINNED_TYPES = GraphType.BINNED_TYPES
GROUPED_TYPES = GraphType.GROUPED_TYPES
MATRIX_TYPES = GraphType.MATRIX_TYPES
FLOATING_TYPES = GraphType.FLOATING_TYPES
