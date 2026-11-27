"""Deterministic rule checks. Python does the maths, never the LLM."""
from datetime import datetime
FMT = ["%Y-%m-%d", "%d/%m/%Y", "%d-%m-%Y", "%d.%m.%Y", "%d %b %Y", "%d %B %Y", "%m/%d/%Y"]
SLABS = [0, 5, 12, 18, 28]

def parse_date(s):
    for f in FMT:
        try:
            return datetime.strptime(str(s).strip(), f)
        except Exception:
            pass
    return None

def validate(inv, existing_numbers=()):
    checks = []
    def add(name, status, msg, expected=None, found=None):
        checks.append(dict(name=name, status=status, message=msg, expected=expected, found=found))
    missing = [k for k in ("invoice_number", "vendor", "invoice_date", "subtotal", "tax", "total") if inv.get(k) in (None, "")]
    add("Required fields", "fail" if missing else "ok",
        "Missing: " + ", ".join(missing) if missing else "All required fields present")
    s, t, g = inv.get("subtotal"), inv.get("tax"), inv.get("total")
    if None not in (s, t, g):
        exp = round(s + t, 2); diff = round(g - exp, 2)
        add("Subtotal + tax = total", "ok" if abs(diff) < 0.01 else "fail",
            "Totals match" if abs(diff) < 0.01 else f"Invoice total differs from calculated total by {abs(diff):,.2f}", exp, g)
        if s:
            rate = t / s * 100
            ok = any(abs(rate - x) <= 0.5 for x in SLABS)
            add("Tax rate plausibility", "ok" if ok else "warn",
                f"Effective tax rate {rate:.1f}%" + ("" if ok else " is not a standard GST slab (0/5/12/18/28%) - verify"))
    items = inv.get("line_items") or []
    if items and s is not None:
        isum = round(sum(float(i.get("amount") or 0) for i in items), 2)
        add("Line items = subtotal", "ok" if abs(isum - s) < 0.01 else "fail",
            "Line items add up" if abs(isum - s) < 0.01 else f"Line items sum to {isum:,.2f}, subtotal is {s:,.2f}", isum, s)
    num = (inv.get("invoice_number") or "").strip().lower()
    dup = bool(num) and num in [str(x).strip().lower() for x in existing_numbers if x]
    add("Duplicate invoice number", "fail" if dup else "ok", "Invoice number already exists" if dup else "No duplicate found")
    d1, d2 = parse_date(inv.get("invoice_date")), parse_date(inv.get("due_date"))
    if inv.get("invoice_date") and not d1:
        add("Dates valid", "warn", "Invoice date could not be read")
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
