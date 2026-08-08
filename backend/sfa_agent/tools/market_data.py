"""Tool-layer executors for the SFAv2 market-data tools.

Each ``execute_*`` function wraps a synchronous datasource call in
``asyncio.to_thread`` and shapes the result like a run_sql result so the
reasoning loop can chart it (the results are stored in prior_tool_results).
"""

import asyncio

from ..datasources import (
    fetch_company_financials as _fetch_financials,
    fetch_exchange_rates as _fetch_rates,
    fetch_market_history as _fetch_history,
)


async def execute_fetch_market_data(
    ticker: str,
    field: str = "close",
    period: str = "1y",
    interval: str = "1d",
) -> dict:
    result = await asyncio.to_thread(_fetch_history, ticker, field, period, interval)
    return result


async def execute_fetch_company_financials(
    ticker: str,
    statement: str = "income",
    period: str = "annual",
) -> dict:
    result = await asyncio.to_thread(_fetch_financials, ticker, statement, period)
    return result


async def execute_fetch_exchange_rates(
    base: str = "EUR",
    symbols: str = "USD,EUR,GBP",
) -> dict:
    result = await asyncio.to_thread(_fetch_rates, base, symbols)
    return result
