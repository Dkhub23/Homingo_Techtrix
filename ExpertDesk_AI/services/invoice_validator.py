"""Deterministic invoice requirements and date checks."""
from datetime import datetime
from services import invoice_calculator
from services.money import parse_decimal

DATE_FORMATS = (
    "%Y-%m-%d", "%d/%m/%Y", "%d-%m-%Y", "%d.%m.%Y",
    "%d %b %Y", "%d %B %Y", "%d-%b-%Y", "%d-%B-%Y",
    "%b %d, %Y", "%B %d, %Y", "%b %d %Y", "%B %d %Y",
    "%m/%d/%Y",
)

def parse_date(s):
    if not s:
        return None
    for f in DATE_FORMATS:
        try:
            return datetime.strptime(str(s).strip(), f)
        except ValueError:
            pass
    return None

def validate(inv, existing_numbers=()):
    checks = []
    def add(name, status, msg, expected=None, found=None):
        checks.append(dict(name=name, status=status, message=msg, expected=expected, found=found))
    missing = [
        label for key, label in (
            ("invoice_number", "invoice number"),
            ("invoice_date", "invoice date"),
            ("vendor", "seller name"),
            ("currency", "currency"),
            ("total", "total"),
        )
        if inv.get(key) in (None, "")
    ]
    line_items = inv.get("line_items")
    if not isinstance(line_items, list) or not line_items:
        missing.append("line items")
    else:
        for index, item in enumerate(line_items, 1):
            if not isinstance(item, dict):
                missing.append(f"line item {index}")
                continue
            amount_available = item.get("amount") not in (None, "") or (
                item.get("quantity") not in (None, "") and item.get("rate") not in (None, "")
            )
            if not str(item.get("description") or "").strip() or not amount_available:
                missing.append(f"line item {index} description or amount")
    if inv.get("buyer_required") and not str(inv.get("buyer_name") or "").strip():
        missing.append("buyer name")
    if inv.get("tax_id_required") and not str(inv.get("seller_tax_id") or "").strip():
        missing.append("seller tax ID")
    tax_amount = parse_decimal(inv.get("total_tax", inv.get("tax")))
    if tax_amount and tax_amount != 0 and not inv.get("tax_components"):
        missing.append("tax breakdown")
    add("Required fields", "fail" if missing else "ok",
        "Missing: " + ", ".join(missing) if missing else "All required fields present")
    calculation = invoice_calculator.validate_invoice(inv)
    for message in calculation["validation_errors"]:
        add("Invoice calculation", "fail", message)
    for message in calculation["validation_warnings"]:
        add("Invoice calculation", "warn", message)
    if not calculation["validation_errors"] and not calculation["validation_warnings"]:
        add("Invoice calculation", "ok", "All invoice amounts reconcile.")
    num = (inv.get("invoice_number") or "").strip().lower()
    dup = bool(num) and num in [str(x).strip().lower() for x in existing_numbers if x]
    add("Duplicate invoice number", "fail" if dup else "ok", "Invoice number already exists" if dup else "No duplicate found")
    d1, d2 = parse_date(inv.get("invoice_date")), parse_date(inv.get("due_date"))
    if inv.get("invoice_date") and not d1:
        add("Dates valid", "fail", "Invoice date could not be read")
    elif d1 and d2 and d2 < d1:
        add("Dates valid", "fail", "Due date is before invoice date")
    elif d1:
        add("Dates valid", "ok", "Dates look valid")
    status = "Verified" if all(c["status"] == "ok" for c in checks) else "Review"
    return checks, status

def failed_checks(checks):
    return [check for check in checks if isinstance(check, dict) and check.get("status") == "fail"]

def can_approve(checks):
    return not failed_checks(checks)
