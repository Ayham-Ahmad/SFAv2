"""Shared constants for the SFA agent pipeline."""

import os

STOPPED_ANSWER = "Generation stopped by user."
STOPPED_EVENT = "stopped"

# Overall cap for one pipeline run (M13). Per-call timeouts are 60s; without a
# total deadline an ANALYSIS run could burn 30+ minutes and hold the SSE stream.
PIPELINE_TIMEOUT_SECONDS = int(os.getenv("SFA_PIPELINE_TIMEOUT_SECONDS", "600"))

# Chart-type groupings used to route each chart_type to the right builder and
# to guardrail graph generation. Values mirror the GraphType enum in api/constants.py.
AXES_TYPES = frozenset({
    "bar", "line", "area", "scatter",
    "candlestick", "bubble", "histogram", "box", "heatmap", "waterfall",
})

PIE_LIKE = frozenset({"pie", "doughnut"})

X2_SUPPORT = frozenset({"bar", "line", "area"})

COMPARISON = frozenset({"line", "bar", "area"})

OHLC_TYPES = frozenset({"candlestick"})
SIZE_TYPES = frozenset({"bubble"})
BINNED_TYPES = frozenset({"histogram"})
GROUPED_TYPES = frozenset({"box"})
MATRIX_TYPES = frozenset({"heatmap"})
FLOATING_TYPES = frozenset({"waterfall"})
