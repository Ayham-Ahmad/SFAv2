"""External data sources for the SFAv2 specialists.

Everything here talks to a live third-party API. Both helpers are synchronous
under the hood (yfinance and httpx) and are called via ``asyncio.to_thread`` by
the tool layer so the async loop never blocks.

Rules:
- Never crash the pipeline: every function returns an ``{"error": ...}`` dict
  instead of raising on a network failure.
- Cap rows so a single tool result cannot blow the context window.
"""

from .market import fetch_market_history, fetch_company_financials
from .forex import fetch_exchange_rates

__all__ = ["fetch_market_history", "fetch_company_financials", "fetch_exchange_rates"]
