from typing import Union, Any
from datetime import datetime, date
from decimal import Decimal, InvalidOperation
import re
import pandas as pd


def format_financial_value(value: Union[int, float, str, None], include_sign: bool = False) -> str:
    if value is None:
        return "0"

    # Decimal keeps full integer precision; float() silently loses digits for
    # values above 2^53, which matters for raw ledger amounts and large counts.
    try:
        if isinstance(value, bool):
            num = Decimal(str(int(value)))
        elif isinstance(value, (int, float, str)):
            num = Decimal(str(value))
        else:
            num = Decimal(str(value))
    except (ValueError, TypeError, InvalidOperation):
        return str(value)

    abs_num = abs(num)
    sign = "-" if num < 0 else ""

    if abs_num >= Decimal("1000000000"):
        formatted = f"{abs_num / Decimal('1000000000'):.2f}".rstrip('0').rstrip('.') + "B"
    elif abs_num >= Decimal("1000000"):
        formatted = f"{abs_num / Decimal('1000000'):.2f}".rstrip('0').rstrip('.') + "M"
    elif abs_num >= Decimal("1000"):
        formatted = f"{abs_num / Decimal('1000'):.2f}".rstrip('0').rstrip('.') + "K"
    else:
        formatted = f"{abs_num:.2f}".rstrip('0').rstrip('.')

    result = f"{sign}{formatted}"

    if include_sign:
        return f"${result}"

    return result


def format_date(date_val: Any) -> str: # 'YYYY-MM-DD'

    if date_val is None or str(date_val).lower() in ['none', 'nan', 'null', '']:
        return ""

    if isinstance(date_val, (datetime, date)):
        return date_val.strftime('%Y-%m-%d')

    if hasattr(date_val, 'strftime'):
        return date_val.strftime('%Y-%m-%d')

    date_str = str(date_val).strip()

    # Disambiguate slash-separated dates: "30/01/2024" is EU, "01/30/2024" is
    # US. When one component exceeds 12 it is unambiguous; when both are <= 12
    # the value is genuinely ambiguous, so keep the EU default.
    slash_match = re.match(r'^(\d{1,2})/(\d{1,2})/(\d{4})$', date_str)
    if slash_match:
        first, second = int(slash_match.group(1)), int(slash_match.group(2))
        if second > 12 and first <= 12:
            try:
                return datetime.strptime(date_str, '%m/%d/%Y').strftime('%Y-%m-%d')
            except ValueError:
                pass
        elif first > 12 and second <= 12:
            try:
                return datetime.strptime(date_str, '%d/%m/%Y').strftime('%Y-%m-%d')
            except ValueError:
                pass

    formats = [
        '%Y-%m-%d',          # 2024-01-30
        '%Y-%m-%d %H:%M:%S', # 2024-01-30 14:30:00
        '%d/%m/%Y',          # 30/01/2024
        '%m/%d/%Y',          # 01/30/2024
        '%Y/%m/%d',          # 2024/01/30
        '%b %d, %Y',         # Jan 30, 2024
        '%d-%m-%Y'           # 30-01-2024
    ]

    for fmt in formats:
        try:
            return datetime.strptime(date_str, fmt).strftime('%Y-%m-%d')
        except ValueError:
            continue

    try:
        return pd.to_datetime(date_str).strftime('%Y-%m-%d')
    except Exception:
        return date_str