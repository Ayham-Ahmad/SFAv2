"""Shared constants for the SFA agent pipeline."""

import os

STOPPED_ANSWER = "Generation stopped by user."
STOPPED_EVENT = "stopped"

# Overall cap for one pipeline run (M13). Per-call timeouts are 60s; without a
# total deadline an ANALYSIS run could burn 30+ minutes and hold the SSE stream.
PIPELINE_TIMEOUT_SECONDS = int(os.getenv("SFA_PIPELINE_TIMEOUT_SECONDS", "600"))
