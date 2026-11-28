INVOICE_FIELDS = (
    "invoice_number", "vendor", "invoice_date", "due_date",
    "subtotal", "tax", "total", "line_items", "status", "decision",
)

def build_package(invoice, failed_checks, original_filename=None):
    return {
        "invoice": {field: invoice.get(field) for field in INVOICE_FIELDS},
        "original_document": original_filename,
        "failed_checks": failed_checks,
    }
