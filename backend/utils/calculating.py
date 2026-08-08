import os
from decimal import Decimal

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

