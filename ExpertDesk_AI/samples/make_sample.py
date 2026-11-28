"""Create a PDF and database fixture set covering common invoice test scenarios."""
import json
import os
import sys
from datetime import datetime

from reportlab.pdfgen import canvas

BASE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if BASE not in sys.path:
    sys.path.insert(0, BASE)

import config
from database import db
from services import gemini_service, invoice_validator

SAMPLE_DIR = os.path.dirname(os.path.abspath(__file__))

CASES = [
    ("TEST-001", "ABC Traders", "10000", "1800", "11800", "ok", "approved"),
    ("TEST-002", "XYZ Supplies", "10000", "1500", "11800", "total_mismatch", "pending"),
    ("TEST-003", "PQR Services", "8000", "1440", "9440", "ok", "pending"),
    ("TEST-004", "Metro Furniture", "12000", "2160", "14160", "line_mismatch", "pending"),
    ("TEST-005", "Fresh Foods", "5000", "900", "5900", "duplicate", "pending"),
    ("TEST-006", "Fresh Foods", "5000", "900", "5900", "duplicate", "rejected"),
    ("TEST-007", "CloudHost India", "20000", "3600", "23600", "ok", "approved"),
    ("TEST-008", "Green Logistics", "15000", "2700", "17700", "invalid_due_date", "pending"),
    ("TEST-009", "Stationery Hub", "3000", "0", "3000", "ok", "approved"),
    ("TEST-010", "Premium Devices", "25000", "6250", "31250", "unusual_tax", "pending"),
    ("TEST-011", "West Coast Media", "6500", "1170", "7670", "missing_vendor", "pending"),
    ("TEST-012", "Northwind Repair", "4200", "756", "4956", "missing_invoice_number", "pending"),
]


def amount(value):
    return float(value)


def make_pdf(case):
    number, vendor, subtotal, tax, total, scenario, decision = case
    path = os.path.join(SAMPLE_DIR, f"Invoice_{number}.pdf")
    canvas_file = canvas.Canvas(path)
    y = 800
    lines = [
        "Vendor: " + (vendor if scenario != "missing_vendor" else ""),
        "INVOICE",
        "Invoice No: " + (number if scenario != "missing_invoice_number" else ""),
        "Invoice Date: " + ("31/02/2026" if scenario == "invalid_due_date" else "24/11/2026"),
        "Due Date: " + ("20/11/2026" if scenario == "invalid_due_date" else "05/12/2026"),
        "Bill To: Sharma Enterprises, Ahmedabad",
        "",
        f"Item: Business services x1 ... Rs. {subtotal}",
        f"Subtotal: Rs. {subtotal}",
        f"GST: Rs. {tax}",
        f"Grand Total: Rs. {total}",
        f"Test scenario: {scenario}",
    ]
    for line in lines:
        canvas_file.drawString(60, y, line)
        y -= 22
    canvas_file.save()
    return path


def fixture_data(case):
    number, vendor, subtotal, tax, total, scenario, decision = case
    if scenario == "missing_vendor":
        vendor = None
    if scenario == "missing_invoice_number":
        number = None

    line_items = [
        {"description": "Business services", "quantity": 1, "amount": amount(subtotal)}
    ]
    if scenario == "line_mismatch":
        line_items = [
            {"description": "Furniture", "quantity": 1, "amount": 11500}
        ]

    invoice_date = "31/02/2026" if scenario == "invalid_due_date" else "24/11/2026"
    due_date = "20/11/2026" if scenario == "invalid_due_date" else "05/12/2026"
    return {
        "invoice_number": number,
        "vendor": vendor,
        "invoice_date": invoice_date,
        "due_date": due_date,
        "subtotal": amount(subtotal),
        "tax": amount(tax),
        "total": amount(total),
        "line_items": line_items,
        "scenario": scenario,
        "decision": decision,
    }


def now():
    return datetime.now().strftime("%Y-%m-%d %H:%M")


def seed():
    os.makedirs(config.UPLOAD_DIR, exist_ok=True)
    db.init_db()

    for case in CASES:
        number = case[0]
        existing = db.q("select id from invoices where invoice_number=?", (number,), one=True)
        if existing:
            db.ex("delete from invoices where id=?", (existing["id"],))

        pdf_path = make_pdf(case)
        filename = os.path.basename(pdf_path)
        stored_name = f"test-{number.lower().replace('-', '-')}.pdf"
        upload_path = os.path.join(config.UPLOAD_DIR, stored_name)
        with open(pdf_path, "rb") as source, open(upload_path, "wb") as target:
            target.write(source.read())

        data = fixture_data(case)
        existing_numbers = [row["invoice_number"] for row in db.q(
            "select invoice_number from invoices"
        )]
        if data["scenario"] == "duplicate":
            existing_numbers.append("TEST-005")
        checks, status = invoice_validator.validate(data, existing_numbers)
        explanation = gemini_service.explain_invoice(
            data, checks, "English", "simple"
        )

        document_id = db.ex(
            "insert into documents(filename,stored_name,ext,doc_type,status,pages,text,uploaded_at)"
            " values(?,?,?,?,?,?,?,?)",
            (
                filename,
                stored_name,
                "pdf",
                "Invoice",
                "Processed",
                1,
                f"Test invoice fixture: {data['scenario']}",
                now(),
            ),
        )
        invoice_id = db.ex(
            "insert into invoices(invoice_number,vendor,invoice_date,due_date,subtotal,tax,total,"
            "line_items,status,decision,checks,explanation,document_id,source,created_at,verified_at)"
            " values(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (
                data["invoice_number"],
                data["vendor"],
                data["invoice_date"],
                data["due_date"],
                data["subtotal"],
                data["tax"],
                data["total"],
                json.dumps(data["line_items"]),
                status,
                data["decision"],
                json.dumps(checks),
                explanation,
                document_id,
                "test_fixture",
                now(),
                now() if status == "Verified" else None,
            ),
        )
        db.ex(
            "insert into ai_tasks(task_type,title,document_id,ref_id,status,result,created_at)"
            " values(?,?,?,?,?,?,?)",
            (
                "Invoice",
                f"Test invoice {number}: {data['scenario']}",
                document_id,
                invoice_id,
                "Completed" if status == "Verified" else "Review",
                explanation,
                now(),
            ),
        )

    print(f"Created {len(CASES)} test invoice PDFs and database records.")


if __name__ == "__main__":
    seed()
