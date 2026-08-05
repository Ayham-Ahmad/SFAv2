import os
from decimal import Decimal
from typing import Dict, Any

from api.constants import AIModel
from backend.providers.base import is_free_provider


def calculate_csv_size_mb(csv_path) -> float:
    size_bytes = os.path.getsize(csv_path)
    return size_bytes / (1024*1024)


def compute_cost(
    provider: str,
    prompt_tokens: int,
    completion_tokens: int,
    input_price: float,
    output_price: float,
    *,
    prompt_cache_hit_tokens: int = 0,
    input_price_cache_hit: float | None = None,
) -> float:
    """Dollar cost of a usage entry.

    Free-tier providers (groq, local) always cost $0 — their token counts are
    still tracked, only the billed cost is zeroed.

    Cache-aware billing: DeepSeek charges dramatically less for prompt tokens
    served from cache. ``prompt_cache_hit_tokens`` are billed at
    ``input_price_cache_hit`` (falling back to ``input_price`` when the row has
    no cache price); the remaining prompt tokens are billed at ``input_price``.
    """
    if is_free_provider(provider):
        return 0.0
    hit_price = input_price if input_price_cache_hit is None else input_price_cache_hit
    hit = max(int(prompt_cache_hit_tokens or 0), 0)
    miss = max(int(prompt_tokens or 0) - hit, 0)
    return float(
        Decimal(str(miss)) / Decimal("1000000") * Decimal(str(input_price))
        + Decimal(str(hit)) / Decimal("1000000") * Decimal(str(hit_price))
        + Decimal(str(completion_tokens)) / Decimal("1000000") * Decimal(str(output_price))
    )


def extract_tokens(response: any, model: str, usage_metrics: Dict[str, Any]) -> Dict[str, Any]:
    p_tokens, c_tokens, t_tokens = 0, 0, 0

    if hasattr(response, 'response_metadata'):
        usage = response.response_metadata.get('token_usage', {})
        p_tokens = usage.get('prompt_tokens', 0)
        c_tokens = usage.get('completion_tokens', 0)
        t_tokens = usage.get('total_tokens', 0)

    elif hasattr(response, 'usage') and response.usage:
        p_tokens = getattr(response.usage, 'prompt_tokens', 0)
        c_tokens = getattr(response.usage, 'completion_tokens', 0)
        t_tokens = getattr(response.usage, 'total_tokens', 0)

    model_tokens = usage_metrics.setdefault("model_tokens", {})
    entry = model_tokens.setdefault(model, {"p_tokens": 0, "c_tokens": 0, "total_tokens": 0})
    entry["p_tokens"] += p_tokens
    entry["c_tokens"] += c_tokens
    entry["total_tokens"] += t_tokens

    return usage_metrics
