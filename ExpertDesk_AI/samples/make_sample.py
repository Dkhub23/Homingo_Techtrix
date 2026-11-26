"""Creates sample invoices (one correct, one with a deliberate mismatch) for the demo."""
from reportlab.pdfgen import canvas
def make(name, num, sub, tax, total):
    c = canvas.Canvas(name); y = 800
    for line in ["ABC Traders", "INVOICE", f"Invoice No: {num}", "Invoice Date: 24/11/2026", "Due Date: 05/12/2026", "Bill To: Sharma Enterprises, Ahmedabad", "",
                 "Item: Office Chairs x5 ... Rs. 6,000", "Item: Desk Lamps x10 ... Rs. 4,000", f"Subtotal: Rs. {sub:,}", f"GST (18%): Rs. {tax:,}", f"Grand Total: Rs. {total:,}"]:
        c.drawString(60, y, line); y -= 22
    c.save()
make("samples/Invoice_001_correct.pdf", "INV-001", 10000, 1800, 11800)
make("samples/Invoice_002_mismatch.pdf", "INV-002", 10000, 1500, 11800)
