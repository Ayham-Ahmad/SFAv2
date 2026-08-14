import json
from typing import Any, Optional


def _parse_model_usage(interaction) -> Optional[dict[str, Any]]:
    """Return the parsed ``model_used`` dict from an interaction (stored as a
    JSON string or already a dict), or None when missing/malformed."""
    mu = interaction.model_used
    if not mu:
        return None
    if isinstance(mu, str):
        try:
            mu = json.loads(mu)
        except (json.JSONDecodeError, TypeError):
            return None
    return mu if isinstance(mu, dict) else None


def get_avg_response_time(response_time_sum: float, response_time_count: int) -> float:
    """Average response time in seconds (0.0 when there are no samples)."""
    return round(response_time_sum / response_time_count, 3) if response_time_count else 0.0


def get_avg_memory_usage(memory_usage_sum: float, memory_usage_count: int) -> float:
    """Average memory usage in MB (0.0 when there are no samples)."""
    return round(memory_usage_sum / memory_usage_count, 2) if memory_usage_count else 0.0


def get_avg_positive_feedback(feedback_positive: int, feedback_total: int) -> float:
    """Positive feedback percentage (0.0 when there is no feedback)."""
    return round((feedback_positive / feedback_total) * 100, 2) if feedback_total > 0 else 0.0
