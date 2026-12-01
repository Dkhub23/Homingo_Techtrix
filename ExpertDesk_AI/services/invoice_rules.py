"""Shared, industry-neutral invoice labels and extraction thresholds."""

DESCRIPTION_HEADERS = (
    "description", "item", "particulars", "service", "product", "details",
)
QUANTITY_HEADERS = (
    "qty", "quantity", "units", "hours", "hrs", "nos", "count",
)
RATE_HEADERS = (
    "rate", "price", "unit price", "unit cost", "cost per unit", "price each",
)
UNIT_HEADERS = ("unit of measure", "uom", "unit")
IDENTIFIER_HEADERS = ("sku", "hsn", "sac", "item code", "product code", "part number")
AMOUNT_HEADERS = (
    "amount", "line amount", "line total", "extended amount", "value", "total",
)
SUBTOTAL_LABELS = ("subtotal", "sub total", "net amount", "taxable value")
TOTAL_LABELS = (
    "grand total", "total payable", "amount due", "balance due",
    "total amount", "invoice total", "total",
)
TAX_LABELS = (
    "cgst", "sgst", "igst", "utgst", "vat", "sales tax", "service tax",
    "cess", "tds", "withholding tax", "gst", "tax",
)
DISCOUNT_LABELS = ("discount", "rebate", "allowance", "coupon")
CHARGE_LABELS = (
    "shipping", "freight", "delivery fee", "packaging", "handling",
    "service charge", "surcharge", "additional charge",
)
KNOWN_CURRENCIES = (
    "INR", "USD", "EUR", "GBP", "CAD", "AUD", "NZD", "SGD",
    "JPY", "CNY", "CHF", "AED", "ZAR", "BRL", "MXN", "KRW",
    "HKD", "SEK", "NOK", "DKK", "PLN", "TRY",
)

HIGH_CONFIDENCE_THRESHOLD = 0.85
MEDIUM_CONFIDENCE_THRESHOLD = 0.60
