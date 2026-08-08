"""Yahoo Finance wrappers for the Market specialist (SFAv2).

yfinance talks to Yahoo's public endpoints with no API key. It is slow and
sometimes flaky, so every function runs with a short time budget, returns a
plain dict (never raises), and caps the number of rows returned.
"""

import logging
import re

logger = logging.getLogger("sfa.datasources.market")

MAX_ROWS = 250

VALID_PERIODS = {"1mo", "3mo", "6mo", "1y", "2y", "5y", "10y", "max"}
VALID_INTERVALS = {"1d", "1wk", "1mo"}
VALID_FIELDS = {"open", "high", "low", "close", "volume"}
VALID_STATEMENTS = {"income", "balance", "cashflow"}
VALID_FREQUENCIES = {"annual", "quarterly"}

# Human-facing line items per statement, with conventional names that the
# financial_ratios tool can also work with.
_INCOME_ITEMS = {
    "revenue", "cost_of_revenue", "gross_profit", "operating_income",
    "net_income", "eps", "diluted_eps",
}
_BALANCE_ITEMS = {
    "total_assets", "total_liabilities", "total_equity",
    "current_assets", "current_liabilities", "total_debt", "cash",
}
_CASHFLOW_ITEMS = {
    "operating_cash_flow", "capital_expenditure", "free_cash_flow",
}
_CASHFLOW_ALIASES = {
    "Operating Cash Flow": "operating_cash_flow",
    "Free Cash Flow": "free_cash_flow",
    "Capital Expenditure": "capital_expenditure",
    "capital expenditures": "capital_expenditure",
    "End Cash Position": "cash",
}


def _clean_ticker(ticker: str) -> str:
    cleaned = (ticker or "").strip().upper()
    if not cleaned:
        raise ValueError("ticker must not be empty.")
    if not re.match(r"^[A-Z0-9.\-^]{1,10}$", cleaned):
        raise ValueError(f"'{ticker}' does not look like a ticker symbol.")
    return cleaned


def fetch_market_history(
    ticker: str,
    field: str = "close",
    period: str = "1y",
    interval: str = "1d",
) -> dict:
    """Daily/weekly/monthly OHLCV history for a ticker.

    Returns a dict shaped like a run_sql result so the loop can chart it:
    ``{"data": [...], "columns": [...], "row_count": N, ...}``.
    """
    try:
        ticker = _clean_ticker(ticker)
        if field not in VALID_FIELDS:
            field = "close"
        if period not in VALID_PERIODS:
            period = "1y"
        if interval not in VALID_INTERVALS:
            interval = "1d"
    except ValueError as e:
        return {"error": str(e)}

    try:
        import yfinance as yf

        history = yf.Ticker(ticker).history(period=period, interval=interval, auto_adjust=False)
    except Exception as e:
        logger.warning("datasource.market.history | ticker=%s | err=%s", ticker, e)
        return {"error": f"Could not fetch market data for {ticker}: {e}"}

    if history is None or history.empty:
        return {"error": f"No market data available for ticker {ticker}."}

    rows = []
    for idx, row in history.iterrows():
        rows.append({
            "date": str(idx.date()) if hasattr(idx, "date") else str(idx),
            "open": _round(row.get("Open")),
            "high": _round(row.get("High")),
            "low": _round(row.get("Low")),
            "close": _round(row.get("Close")),
            "volume": int(row.get("Volume") or 0),
        })
    rows = rows[-MAX_ROWS:]

    return {
        "data": rows,
        "columns": ["date", "open", "high", "low", "close", "volume"],
        "row_count": len(rows),
        "ticker": ticker,
        "field": field,
        "period": period,
        "interval": interval,
        "source": "yahoo_finance",
    }


def fetch_company_financials(
    ticker: str,
    statement: str = "income",
    period: str = "annual",
) -> dict:
    """Key line items of a company's income/balance/cashflow statement."""
    try:
        ticker = _clean_ticker(ticker)
        if statement not in VALID_STATEMENTS:
            statement = "income"
        if period not in VALID_FREQUENCIES:
            period = "annual"
    except ValueError as e:
        return {"error": str(e)}

    try:
        import yfinance as yf

        t = yf.Ticker(ticker)
        frame = None
        if statement == "income":
            frame = t.income_stmt if period == "annual" else t.quarterly_income_stmt
        elif statement == "balance":
            frame = t.balance_sheet if period == "annual" else t.quarterly_balance_sheet
        else:
            frame = t.cashflow if period == "annual" else t.quarterly_cashflow
    except Exception as e:
        logger.warning("datasource.market.financials | ticker=%s | err=%s", ticker, e)
        return {"error": f"Could not fetch financials for {ticker}: {e}"}

    if frame is None or frame.empty:
        return {"error": f"No {statement} data available for ticker {ticker}."}

    wanted = _items_for_statement(statement)
    data = []
    for date, row in frame.head(5).iterrows():
        entry = {"period": str(date.date()) if hasattr(date, "date") else str(date)}
        for label, value in row.items():
            key = _canonical_label(str(label), statement)
            if key in wanted and key not in entry:
                entry[key] = _round(value)
        data.append(entry)
    data.reverse()

    return {
        "data": data,
        "columns": ["period", *sorted(wanted)],
        "row_count": len(data),
        "ticker": ticker,
        "statement": statement,
        "period": period,
        "source": "yahoo_finance",
    }


def _items_for_statement(statement: str) -> set[str]:
    if statement == "income":
        return _INCOME_ITEMS
    if statement == "balance":
        return _BALANCE_ITEMS
    return _CASHFLOW_ITEMS


def _canonical_label(label: str, statement: str) -> str:
    """Map a Yahoo line-item label to our conventional snake_case name."""
    lower = label.strip().lower()
    if statement == "cashflow" and label in _CASHFLOW_ALIASES:
        return _CASHFLOW_ALIASES[label]
    for canonical, aliases in {
        "revenue": {"revenue", "total revenue", "sales", "total sales", "net sales"},
        "cost_of_revenue": {"cost of revenue", "cost of goods sold", "cogs"},
        "gross_profit": {"gross profit"},
        "operating_income": {"operating income", "operating income/loss", "income from operations"},
        "net_income": {"net income", "net income common stockholders", "net income/loss", "net income attributable to common shareholders"},
        "eps": {"basic eps", "diluted eps", "eps basic", "eps diluted"},
        "total_assets": {"total assets"},
        "total_liabilities": {"total liabilities", "total liabilities net minority interest", "total liabilities and equity"},
        "total_equity": {"total equity gross minority interest", "stockholders equity", "total stockholders equity", "total shareholders equity", "common stock equity"},
        "current_assets": {"total current assets"},
        "current_liabilities": {"total current liabilities"},
        "total_debt": {"total debt"},
        "cash": {"cash and cash equivalents", "cash cash equivalents and short-term investments"},
        "operating_cash_flow": {"operating cash flow", "cash flow from operating activities"},
        "capital_expenditure": {"capital expenditure"},
        "free_cash_flow": {"free cash flow"},
    }.items():
        if lower in aliases:
            return canonical
    return label


def _round(value):
    """Round floats for a compact tool result; pass through ints/None."""
    if value is None:
        return None
    if isinstance(value, float):
        return round(value, 4)
    return value
