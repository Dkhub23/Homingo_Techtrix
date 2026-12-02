import os
import tempfile
import unittest
from decimal import Decimal
from pathlib import Path

from reportlab.lib import colors
from reportlab.lib.pagesizes import letter
from reportlab.platypus import PageBreak, SimpleDocTemplate, Table, TableStyle

from services.document_classifier import classify
from services.gemini_service import guess_category, regex_invoice
from services.invoice_calculator import validate_invoice
from services.invoice_validator import validate
from services.pdf_processor import extract_pages, extract_pdf_tables


REGRESSION_PDF = Path(__file__).parent / "fixtures" / "AOS-2026-104.pdf"


class GenericInvoiceExtractionTests(unittest.TestCase):
    def test_restaurant_receipt_is_classified_and_reconciled(self):
        text = (
            "THE SAMPLE SPOON\nRESTAURANT RECEIPT - FICTIONAL TEST DATA\n"
            "Receipt No. SS-4582\nDate 30-Nov-2026 1:15 PM\nTable 07\nGuests 2\n"
            "ITEM QTY AMOUNT\nPaneer Tikka 1 ₹280.00\nVeg Thali 2 ₹500.00\n"
            "Masala Chaas 2 ₹100.00\nSubtotal ₹880.00\nService charge (5%) ₹44.00\n"
            "CGST (2.5% of subtotal) ₹22.00\nSGST (2.5% of subtotal) ₹22.00\n"
            "Round-off ₹0.00\nGRAND TOTAL ₹968.00\nPaid by UPI ₹968.00\nBalance due ₹0.00"
        )

        invoice = regex_invoice(text)
        calculation = validate_invoice(invoice)
        checks, status = validate(invoice)

        self.assertEqual(classify(text), "Restaurant Bill")
        self.assertEqual(invoice["invoice_number"], "SS-4582")
        self.assertEqual(invoice["vendor"], "THE SAMPLE SPOON")
        self.assertEqual(invoice["invoice_date"], "2026-11-30")
        self.assertEqual(invoice["currency"], "INR")
        self.assertEqual(invoice["subtotal"], Decimal("880.00"))
        self.assertEqual(invoice["additional_charges"], [
            {"name": "Service charge", "amount": Decimal("44.00")}
        ])
        self.assertEqual(invoice["total_tax"], Decimal("44.00"))
        self.assertEqual(invoice["total"], Decimal("968.00"))
        self.assertEqual(invoice["paid_amount"], Decimal("968.00"))
        self.assertEqual(invoice["balance_due"], Decimal("0.00"))
        self.assertEqual(calculation["calculated_total"], "968.00")
        self.assertEqual(calculation["calculated_balance_due"], "0.00")
        self.assertEqual(status, "Verified")
        self.assertTrue(all(check["status"] == "ok" for check in checks))

    def test_indian_gst_labels_override_currency_symbol_ocr_noise(self):
        invoice = regex_invoice(
            "Receipt No. S$S-4582\nCGST 2.5% 22.00\nSGST 2.5% 22.00\nGrand Total 968.00"
        )

        self.assertEqual(invoice["currency"], "INR")

    def test_expense_categorization_preserves_existing_vendor_aliases(self):
        examples = {
            "Swiggy": "Food",
            "Zomato": "Food",
            "Uber": "Transport",
            "Ola": "Transport",
        }

        for description, expected in examples.items():
            with self.subTest(description=description):
                self.assertEqual(guess_category(description), expected)

    def test_regression_invoice_extracts_and_reconciles_every_required_field(self):
        pages = extract_pages(str(REGRESSION_PDF), "pdf")
        invoice = regex_invoice("\n".join(pages), extract_pdf_tables(str(REGRESSION_PDF)))
        calculation = validate_invoice(invoice)
        checks, status = validate(invoice)

        self.assertEqual(invoice["invoice_number"], "AOS-2026-104")
        self.assertEqual(invoice["invoice_date"], "2026-11-30")
        self.assertEqual(invoice["due_date"], "2026-11-30")
        self.assertEqual(invoice["vendor"], "Aarav Office Supplies (Fictional)")
        self.assertEqual(invoice["seller_tax_id"], "24AAAAA0000A1Z5")
        self.assertEqual(invoice["buyer_name"], "Demo Tech Studio (Fictional)")
        self.assertEqual(invoice["currency"], "INR")
        self.assertEqual(
            invoice["line_items"],
            [
                {"description": "A4 Paper Box", "quantity": Decimal("5"), "rate": Decimal("250.00"), "amount": Decimal("1250.00")},
                {"description": "Ball Pen Pack", "quantity": Decimal("10"), "rate": Decimal("40.00"), "amount": Decimal("400.00")},
                {"description": "Desk Organizer", "quantity": Decimal("2"), "rate": Decimal("350.00"), "amount": Decimal("700.00")},
            ],
        )
        self.assertEqual(invoice["subtotal"], Decimal("2350.00"))
        self.assertEqual(invoice["tax"], Decimal("423.00"))
        self.assertEqual(invoice["total"], Decimal("2773.00"))
        self.assertEqual(calculation["calculated_subtotal"], "2350.00")
        self.assertEqual(calculation["calculated_tax"], "423.00")
        self.assertEqual(calculation["calculated_total"], "2773.00")
        self.assertTrue(calculation["is_valid"])
        self.assertEqual(status, "Verified")
        self.assertTrue(all(check["status"] == "ok" for check in checks))

    def test_tax_inclusive_vat_is_inferred_without_warnings(self):
        invoice = regex_invoice(
            "Invoice No: VAT-1\nInvoice Date: 2026-11-30\nSeller: Example Ltd\n"
            "Currency: EUR\nDescription Qty Rate Amount\nService 1 118.00 118.00\n"
            "Subtotal 118.00\nVAT 18% 18.00\nTotal 118.00\nPrices include tax"
        )

        result = validate_invoice(invoice)

        self.assertTrue(result["is_valid"])
        self.assertTrue(result["tax_inclusive"])
        self.assertEqual(result["calculated_tax"], "18.00")
        self.assertEqual(result["calculated_total"], "118.00")
        self.assertEqual(result["validation_warnings"], [])

    def test_interstate_invoice_only_shows_igst(self):
        invoice = regex_invoice(
            "Invoice No: IGST-1\nInvoice Date: 2026-11-30\nSeller: Example Ltd GSTIN 24AAAAA0000A1Z5\n"
            "Bill To: Another State Ltd\nDescription Qty Rate Amount\nConsulting 1 100.00 100.00\n"
            "Subtotal 100.00\nIGST 18% 18.00\nGrand Total 118.00"
        )
        result = validate_invoice(invoice)

        self.assertEqual(invoice["currency"], "INR")
        self.assertEqual([tax["name"] for tax in result["tax_components"]], ["IGST"])
        self.assertTrue(result["is_valid"])
        self.assertEqual(result["calculated_total"], "118.00")

    def test_foreign_currency_and_separate_tax_are_supported(self):
        invoice = regex_invoice(
            "Invoice Number: EU-1\nInvoice Date: Nov 30, 2026\nSeller: Example Services\n"
            "Currency: EUR\nDescription Quantity Unit Price Line Total\n"
            "Support 2 €50.00 €100.00\nNet amount €100.00\nVAT 20% €20.00\n"
            "Amount Due €120.00"
        )
        result = validate_invoice(invoice)

        self.assertEqual(invoice["currency"], "EUR")
        self.assertEqual(invoice["invoice_date"], "2026-11-30")
        self.assertEqual(invoice["line_items"][0]["rate"], Decimal("50.00"))
        self.assertEqual(invoice["line_items"][0]["amount"], Decimal("100.00"))
        self.assertTrue(result["is_valid"])
        self.assertEqual(result["calculated_total"], "120.00")

    def test_discount_shipping_and_tax_reconcile(self):
        invoice = regex_invoice(
            "Invoice No: ADJ-1\nInvoice Date: 2026-11-30\nSeller: Example Services\nCurrency: USD\n"
            "Description Qty Rate Amount\nSupport 1 100.00 100.00\n"
            "Subtotal 100.00\nDiscount 10.00\nShipping 5.00\nVAT 10% 9.00\nTotal Payable 104.00"
        )
        result = validate_invoice(invoice)

        self.assertEqual(invoice["discount_amount"], Decimal("10.00"))
        self.assertEqual(invoice["additional_charges"], [{"name": "Shipping", "amount": Decimal("5.00")}])
        self.assertTrue(result["is_valid"])
        self.assertEqual(result["calculated_tax"], "9.00")
        self.assertEqual(result["calculated_total"], "104.00")

    def test_party_addresses_tax_ids_and_net_terms_are_extracted(self):
        invoice = regex_invoice(
            "Seller Name: Example GmbH\nSeller Address: 12 Market Street, Berlin\n"
            "Seller VAT ID: DE123456789\nBuyer Name: Client GmbH\n"
            "Buyer Address: 8 Main Road, Munich\nBuyer VAT ID: DE987654321\n"
            "Invoice No: NET-30\nInvoice Date: 2026-01-30\nPayment Terms: Net 30 days"
        )

        self.assertEqual(invoice["vendor"], "Example GmbH")
        self.assertEqual(invoice["seller_address"], "12 Market Street, Berlin")
        self.assertEqual(invoice["seller_tax_id"], "DE123456789")
        self.assertEqual(invoice["buyer_name"], "Client GmbH")
        self.assertEqual(invoice["buyer_address"], "8 Main Road, Munich")
        self.assertEqual(invoice["buyer_tax_id"], "DE987654321")
        self.assertTrue(invoice["buyer_required"])
        self.assertEqual(invoice["due_date"], "2026-03-01")

    def test_per_line_discount_and_tax_columns_are_reconciled(self):
        table = [[
            ["Description", "Qty", "Rate", "Discount", "Tax %", "Tax Amount", "Amount"],
            ["Support", "1", "100.00", "10.00", "10%", "9.00", "90.00"],
        ]]
        invoice = regex_invoice(
            "Invoice No: TABLE-1\nInvoice Date: 2026-11-30\nSeller: Example Services\n"
            "Currency: USD\nSubtotal 90.00\nTotal 99.00",
            table,
        )

        result = validate_invoice(invoice)

        self.assertEqual(invoice["line_items"][0]["discount_amount"], Decimal("10.00"))
        self.assertEqual(invoice["tax_components"][0]["taxable_base"], Decimal("90.00"))
        self.assertEqual(invoice["tax_components"][0]["rate"], Decimal("10"))
        self.assertTrue(result["is_valid"])
        self.assertEqual(result["calculated_total"], "99.00")

    def test_table_extraction_handles_repeated_headers_and_identifier_columns(self):
        tables = [
            [
                ["Product", "HSN", "Units", "Unit Price", "Line Total"],
                ["Paper", "4802", "2", "$10.00", "$20.00"],
            ],
            [
                ["Product", "HSN", "Units", "Unit Price", "Line Total"],
                ["Pens", "9608", "4", "$10.00", "$40.00"],
            ],
        ]
        invoice = regex_invoice(
            "Invoice No: MULTI-1\nInvoice Date: 2026-11-30\nSeller: Example Store\n"
            "Currency: USD\nSubtotal $60.00\nGrand Total $60.00",
            tables,
        )

        self.assertEqual([item["description"] for item in invoice["line_items"]], ["Paper", "Pens"])
        self.assertEqual([item["item_code"] for item in invoice["line_items"]], ["4802", "9608"])
        self.assertEqual(validate_invoice(invoice)["status"], "valid")

    def test_pdf_table_extraction_reads_repeated_headers_across_pages(self):
        with tempfile.TemporaryDirectory() as directory:
            path = os.path.join(directory, "multi-page-invoice.pdf")
            document = SimpleDocTemplate(path, pagesize=letter)
            story = []
            for rows in (
                [["Description", "HSN", "Qty", "Rate", "Amount"], ["Paper", "4802", "2", "10.00", "20.00"]],
                [["Description", "HSN", "Qty", "Rate", "Amount"], ["Pens", "9608", "4", "10.00", "40.00"]],
            ):
                table = Table(rows, colWidths=[160, 70, 50, 80, 80])
                table.setStyle(TableStyle([("GRID", (0, 0), (-1, -1), 0.5, colors.black)]))
                story.extend((table, PageBreak()))
            document.build(story)
            tables = extract_pdf_tables(path)

        invoice = regex_invoice(
            "Invoice No: PDF-MULTI-1\nInvoice Date: 2026-11-30\nSeller: Example Store\n"
            "Currency: USD\nSubtotal 60.00\nGrand Total 60.00",
            tables,
        )

        self.assertEqual([item["description"] for item in invoice["line_items"]], ["Paper", "Pens"])
        self.assertEqual(validate_invoice(invoice)["status"], "valid")

    def test_low_quality_scanned_text_returns_low_confidence_without_crashing(self):
        invoice = regex_invoice("� ░▒  \n -- ")

        self.assertEqual(invoice["confidence"], "low")
        self.assertLess(invoice["confidence_score"], 60)
        self.assertEqual(invoice["line_items"], [])

    def test_wrong_total_fails_with_exact_difference(self):
        pages = extract_pages(str(REGRESSION_PDF), "pdf")
        invoice = regex_invoice("\n".join(pages), extract_pdf_tables(str(REGRESSION_PDF)))
        invoice["total"] = Decimal("2800.00")
        result = validate_invoice(invoice)

        self.assertEqual(result["status"], "invalid")
        self.assertTrue(any("closest difference is 27.00" in error for error in result["validation_errors"]))


if __name__ == "__main__":
    unittest.main()
