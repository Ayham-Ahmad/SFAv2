"""European Central Bank exchange-rate wrapper for the Market specialist (SFAv2).

frankfurter.app mirrors the ECB's daily reference rates and needs no API key.
"""

import logging

logger = logging.getLogger("sfa.datasources.forex")

_BASE_URL = "https://api.frankfurter.app/latest"
_TIMEOUT_SECONDS = 10.0


def fetch_exchange_rates(base: str = "EUR", symbols: str = "USD,EUR,GBP") -> dict:
    """Latest ECB reference rates for ``symbols`` per unit of ``base``."""
    base = (base or "EUR").strip().upper()
    symbols = (symbols or "USD,EUR,GBP").strip().upper()

    if not base.isalpha() or len(base) != 3:
        return {"error": f"Invalid base currency: '{base}'. Use a 3-letter code like EUR or USD."}

    symbol_list = [s.strip() for s in symbols.split(",") if s.strip()]
    invalid = [s for s in symbol_list if not (s.isalpha() and len(s) == 3)]
    if invalid:
        return {"error": f"Invalid currency codes: {invalid}. Use 3-letter codes like EUR or USD."}

    params = {"base": base, "symbols": ",".join(symbol_list)}
    try:
        import httpx

        response = httpx.get(_BASE_URL, params=params, timeout=_TIMEOUT_SECONDS, follow_redirects=True)
        response.raise_for_status()
        payload = response.json()
    except Exception as e:
        logger.warning("datasource.forex | base=%s | err=%s", base, e)
        return {"error": f"Could not fetch exchange rates: {e}"}

    rates = payload.get("rates") or {}
    if not rates:
        return {"error": f"No exchange rates available for base {base}."}

    data = [{"currency": code, "rate_per_base": round(float(rate), 6)} for code, rate in sorted(rates.items())]
    return {
        "data": data,
        "columns": ["currency", "rate_per_base"],
        "row_count": len(data),
        "base": base,
        "date": payload.get("date", ""),
        "source": "frankfurter_app_ecb",
    }
