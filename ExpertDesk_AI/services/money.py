"""Shared exact-decimal parsing and formatting for invoice amounts."""

import re
from decimal import Decimal, InvalidOperation


_CURRENCY_MARKERS = re.compile(
    r"(?:INR|USD|EUR|GBP|CAD|AUD|NZD|SGD|JPY|CNY|CHF|AED|ZAR|BRL|MXN|KRW|"
    r"HKD|SEK|NOK|DKK|PLN|TRY|Rs\.?|₹|\$|€|£|¥)",
    re.IGNORECASE,
)


def parse_decimal(value):
    """Parse common invoice number formats without converting through float."""
    if value is None or isinstance(value, bool):
        return None
    if isinstance(value, Decimal):
        return value if value.is_finite() else None
    raw = str(value).strip()
    if not raw:
        return None

    negative = raw.startswith("(") and raw.endswith(")")
    if negative:
        raw = raw[1:-1].strip()
    raw = _CURRENCY_MARKERS.sub("", raw).replace(",", "").strip()
    if raw.startswith("+"):
        raw = raw[1:].strip()
    try:
        number = Decimal(raw)
    except InvalidOperation:
        return None
    if not number.is_finite():
        return None
    return -number if negative else number


def decimal_text(value):
    """Return a JSON- and SQLite-compatible exact decimal representation."""
    number = parse_decimal(value)
    return format(number, "f") if number is not None else None
