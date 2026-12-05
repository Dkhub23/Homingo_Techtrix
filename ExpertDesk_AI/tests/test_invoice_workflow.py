import io
import json
import os
import unittest
from unittest.mock import patch

from services import escalation_service, invoice_validator
from services.gemini_service import regex_invoice
import app
from database import db
from tests.test_support import AuthenticatedWorkspaceTestCase


class InvoiceApprovalTests(unittest.TestCase):
    def test_failed_checks_block_approval(self):
        checks = [
            {"name": "Totals", "status": "fail"},
            {"name": "Date", "status": "warn"},
        ]

        self.assertFalse(invoice_validator.can_approve(checks))
        self.assertEqual(invoice_validator.failed_checks(checks), [checks[0]])

    def test_warnings_do_not_block_approval(self):
        self.assertTrue(invoice_validator.can_approve([{"name": "Tax", "status": "warn"}]))


class EscalationPackageTests(unittest.TestCase):
    def test_package_contains_invoice_document_and_failures(self):
        invoice = {
            "invoice_number": "INV-002",
            "vendor": "ABC Traders",
            "total": 11800,
            "line_items": [{"description": "Work", "amount": 1000}],
        }
        failures = [{"name": "Totals", "status": "fail", "message": "Mismatch"}]

        package = escalation_service.build_package(invoice, failures, "invoice.pdf")

        self.assertEqual(package["invoice"]["invoice_number"], "INV-002")
        self.assertEqual(package["original_document"], "invoice.pdf")
        self.assertEqual(package["failed_checks"], failures)
        self.assertEqual(package["invoice"]["line_items"], invoice["line_items"])


class InvoiceRecheckApiTests(AuthenticatedWorkspaceTestCase):
    def setUp(self):
        super().setUp()
        self.invoice = {
            "invoice_number": "INV-RECHECK",
            "vendor": "Example Services",
            "invoice_date": "2026-11-30",
            "subtotal": 100,
            "tax": 18,
            "total_tax": 18,
            "total": 118,
            "currency": "INR",
            "tax_inclusive": False,
            "tax_components": [
                {"name": "CGST", "rate": 9, "amount": 9, "taxable_base": 100},
                {"name": "SGST", "rate": 9, "amount": 9, "taxable_base": 100},
            ],
            "line_items": [{"description": "Work", "quantity": 1, "rate": 100, "amount": 100}],
        }

    def test_invoice_review_has_back_to_invoices_link(self):
        with patch.object(app.ai, "explain_invoice", return_value="Review calculations."):
            invoice_id = app.save_invoice(None, self.invoice, source="manual")

        response = self.client.get(f"/invoices/{invoice_id}")

        self.assertEqual(response.status_code, 200)
        self.assertIn(b'href="/invoices"', response.data)
        self.assertIn(b"Back to invoices", response.data)

    def test_api_rechecks_current_invoice_data(self):
        response = self.client.post("/api/invoices/recheck", json={"invoice": self.invoice})

        self.assertEqual(response.status_code, 200)
        result = response.get_json()
        self.assertTrue(result["is_valid"])
        self.assertEqual(result["calculated_subtotal"], "100.00")
        self.assertEqual(result["calculated_tax"], "18.00")
        self.assertEqual(result["calculated_total"], "118.00")

    def test_api_rechecks_gst_using_subtotal_when_shared_base_is_implicit(self):
        invoice = dict(self.invoice)
        invoice.update({
            "subtotal": 2350,
            "tax": 423,
            "total_tax": 423,
            "total": 2773,
            "tax_inclusive": None,
            "line_items": [{"description": "Taxable goods", "quantity": 1, "rate": 2350, "amount": 2350}],
            "tax_components": [
                {"name": "CGST", "rate": 9, "amount": 211.50},
                {"name": "SGST", "rate": 9, "amount": 211.50},
            ],
        })

        response = self.client.post("/api/invoices/recheck", json={"invoice": invoice})

        self.assertEqual(response.status_code, 200)
        result = response.get_json()
        self.assertEqual(result["status"], "valid")
        self.assertEqual(result["calculated_tax"], "423.00")
        self.assertEqual(result["calculated_total"], "2773.00")

    def test_scanned_image_upload_uses_gemini_vision_when_ocr_is_unavailable(self):
        vision_result = {
            "invoice_number": "IMG-100",
            "vendor": "Vision Cafe",
            "invoice_date": "2026-11-30",
            "subtotal": 100,
            "tax": 5,
            "total_tax": 5,
            "total": 105,
            "currency": "INR",
            "line_items": [{"description": "Meal", "quantity": 1, "rate": 100, "amount": 100}],
            "confidence": "high",
        }
        source_image = b"image bytes from uploaded PNG"
        with patch.object(app.config, "GEMINI_VISION_FALLBACK", True), patch.object(
            app.ai, "available", return_value=True
        ), patch.object(
            app.pdf_processor,
            "extract_pages",
            side_effect=app.pdf_processor.OCRUnavailableError("Tesseract is unavailable."),
        ), patch.object(
            app.ai, "extract_invoice_with_media", return_value=vision_result
        ) as extract_media, patch.object(
            app.ai, "explain_invoice", return_value="Vision extraction completed."
        ):
            response = self.client.post("/check-invoice", data={
                "mode": "upload",
                "file": (io.BytesIO(source_image), "restaurant.png"),
            })

        self.assertEqual(response.status_code, 302)
        self.assertEqual(extract_media.call_args.args[0:2], ("", []))
        self.assertEqual(extract_media.call_args.args[2:], (source_image, "image/png", []))
        invoice = db.q(
            "select invoice_number,vendor,confidence from invoices where invoice_number='IMG-100'",
            one=True,
        )
        self.assertEqual(invoice["vendor"], "Vision Cafe")
        self.assertEqual(invoice["confidence"], "high")

    def test_restaurant_receipt_upload_is_verified_with_separate_service_charge_and_tax(self):
        receipt_text = (
            "THE SAMPLE SPOON\nRESTAURANT RECEIPT - FICTIONAL TEST DATA\n"
            "Receipt No. SS-4582\nDate 30-Nov-2026 1:15 PM\nTable 07\nGuests 2\n"
            "ITEM QTY AMOUNT\nPaneer Tikka 1 ₹280.00\nVeg Thali 2 ₹500.00\n"
            "Masala Chaas 2 ₹100.00\nSubtotal ₹880.00\nService charge (5%) ₹44.00\n"
            "CGST (2.5% of subtotal) ₹22.00\nSGST (2.5% of subtotal) ₹22.00\n"
            "Round-off ₹0.00\nGRAND TOTAL ₹968.00\nPaid by UPI ₹968.00\nBalance due ₹0.00"
        )
        with patch.object(app.ai, "available", return_value=False), patch.object(
            app.pdf_processor, "extract_pages", return_value=[receipt_text]
        ), patch.object(
            app.ai, "extract_invoice", return_value=regex_invoice(receipt_text)
        ), patch.object(app.ai, "explain_invoice", return_value="Receipt totals reconcile."):
            response = self.client.post("/check-invoice", data={
                "mode": "upload",
                "file": (io.BytesIO(b"local OCR test image"), "sample-spoon.jpeg"),
            })

        self.assertEqual(response.status_code, 302)
        invoice_id = int(response.headers["Location"].rsplit("/", 1)[-1])
        invoice = db.q(
            "select status,document_id,subtotal,tax,total from invoices where id=?",
            (invoice_id,),
            one=True,
        )
        document = db.q("select doc_type from documents where id=?", (invoice["document_id"],), one=True)
        self.assertEqual(invoice["status"], "Verified")
        self.assertEqual((invoice["subtotal"], invoice["tax"], invoice["total"]), (880.0, 44.0, 968.0))
        self.assertEqual(document["doc_type"], "Restaurant Bill")

    def test_photo_upload_uses_vision_even_when_ocr_returns_text(self):
        vision_result = {
            "invoice_number": "IMG-101",
            "vendor": "Vision Cafe",
            "subtotal": 100,
            "tax": 5,
            "total_tax": 5,
            "total": 105,
            "line_items": [{"description": "Meal", "quantity": 1, "rate": 100, "amount": 100}],
            "confidence": "high",
        }
        source_image = b"readable but inaccurate OCR image"
        ocr_text = "OCR guessed total: 999"
        with patch.object(app.config, "GEMINI_VISION_FALLBACK", True), patch.object(
            app.ai, "available", return_value=True
        ), patch.object(
            app.pdf_processor, "extract_pages", return_value=[ocr_text]
        ), patch.object(
            app.ai, "extract_invoice", return_value={"invoice_number": "OCR-ERROR"}
        ) as extract_text, patch.object(
            app.ai, "extract_invoice_with_media", return_value=vision_result
        ) as extract_media, patch.object(
            app.ai, "explain_invoice", return_value="Vision extraction completed."
        ):
            response = self.client.post("/check-invoice", data={
                "mode": "upload",
                "file": (io.BytesIO(source_image), "restaurant.png"),
            })

        self.assertEqual(response.status_code, 302)
        extract_text.assert_not_called()
        self.assertEqual(extract_media.call_args.args[0:2], (ocr_text, [ocr_text]))
        self.assertEqual(extract_media.call_args.args[2:], (source_image, "image/png", []))
        invoice = db.q(
            "select invoice_number,vendor from invoices where invoice_number='IMG-101'",
            one=True,
        )
        self.assertEqual(invoice["vendor"], "Vision Cafe")

    def test_photo_upload_does_not_save_empty_invoice_when_vision_fails(self):
        vision_error = "Gemini quota or request limit reached (HTTP 429)."
        with patch.object(app.ai, "available", return_value=True), patch.object(
            app.pdf_processor,
            "extract_pages",
            side_effect=app.pdf_processor.OCRUnavailableError("Tesseract is unavailable."),
        ), patch.object(
            app.ai,
            "extract_invoice_with_media",
            return_value={
                "invoice_number": None,
                "vendor": None,
                "subtotal": None,
                "total": None,
                "line_items": [],
                "extraction_error": vision_error,
            },
        ):
            response = self.client.post(
                "/check-invoice",
                data={"mode": "upload", "file": (io.BytesIO(b"image bytes"), "receipt.png")},
                follow_redirects=True,
            )

        self.assertEqual(response.status_code, 200)
        self.assertIn(b"HTTP 429", response.data)
        self.assertEqual(db.q("select count(*) as count from invoices", one=True)["count"], 0)

    def test_api_rejects_non_object_invoice_payload(self):
        response = self.client.post("/api/invoices/recheck", json={"invoice": []})

        self.assertEqual(response.status_code, 400)
        self.assertIn("Invoice data must be a JSON object", response.get_json()["error"])

    def test_regression_invoice_pdf_upload_is_processed_with_its_line_items(self):
        fixture_path = os.path.join(
            app.config.BASE, "tests", "fixtures", "AOS-2026-104.pdf"
        )
        with open(fixture_path, "rb") as fixture:
            fixture_content = fixture.read()
        with patch.object(app.ai, "generate", return_value=None), patch.object(
            app.ai, "explain_invoice", return_value="Rule-based review."
        ):
            response = self.client.post("/check-invoice", data={
                "mode": "upload",
                "file": (io.BytesIO(fixture_content), "AOS-2026-104.pdf"),
            })

        self.assertEqual(response.status_code, 302)
        invoice = db.q(
            "select subtotal,tax,total,line_items,invoice_data from invoices where invoice_number='AOS-2026-104'",
            one=True,
        )
        self.assertEqual(invoice["subtotal"], 2350)
        self.assertEqual(invoice["tax"], 423)
        self.assertEqual(invoice["total"], 2773)
        self.assertEqual(len(json.loads(invoice["line_items"])), 3)
        self.assertEqual(json.loads(invoice["invoice_data"])["currency"], "INR")

    def test_edit_page_persists_rich_fields_and_renders_validation_panel(self):
        with patch.object(app.ai, "explain_invoice", return_value="Review calculations."):
            invoice_id = app.save_invoice(None, self.invoice, source="manual")
        response = self.client.get(f"/invoices/{invoice_id}")

        self.assertEqual(response.status_code, 200)
        body = response.get_data(as_text=True)
        self.assertIn("Invoice Calculation &amp; Validation", body)
        self.assertIn('name="line_rate"', body)

        with patch.object(app.ai, "explain_invoice", return_value="Review calculations."):
            update = dict(self.invoice)
            update["subtotal"] = 120
            update["tax"] = 18
            update["total_tax"] = 18
            update["total"] = 138
            update["line_items"] = [
                {"description": "Work", "quantity": 1, "rate": 120, "amount": 120}
            ]
            response = self.client.post(f"/invoices/{invoice_id}", data={
                "action": "save",
                "invoice_number": update["invoice_number"],
                "vendor": update["vendor"],
                "invoice_date": update["invoice_date"],
                "subtotal": "120",
                "tax": "18",
                "total": "138",
                "currency": "INR",
                "tax_inclusive": "false",
                "line_description": ["Work"],
                "line_quantity": ["1"],
                "line_rate": ["120"],
                "line_amount": ["120"],
                "tax_name": ["CGST", "SGST"],
                "tax_rate": ["9", "9"],
                "tax_amount": ["9", "9"],
                "taxable_base": ["100", "100"],
            })

        self.assertEqual(response.status_code, 302)
        saved = db.q("select invoice_data from invoices where id=?", (invoice_id,), one=True)
        saved_data = json.loads(saved["invoice_data"])
        self.assertEqual(saved_data["line_items"][0]["rate"], "120")
        self.assertEqual(saved_data["tax_components"][1]["name"], "SGST")

    def test_approving_invoice_returns_to_invoice_list_to_check_another(self):
        with patch.object(app.ai, "explain_invoice", return_value="Review calculations."):
            invoice_id = app.save_invoice(None, self.invoice, source="manual")

        response = self.client.post(f"/invoices/{invoice_id}", data={
            "action": "approve",
            "invoice_number": self.invoice["invoice_number"],
            "vendor": self.invoice["vendor"],
            "invoice_date": self.invoice["invoice_date"],
            "due_date": "",
            "subtotal": "100",
            "tax": "18",
            "total": "118",
            "currency": "INR",
            "tax_inclusive": "false",
            "buyer_required": "false",
            "line_description": ["Work"],
            "line_quantity": ["1"],
            "line_rate": ["100"],
            "line_amount": ["100"],
            "tax_name": ["CGST", "SGST"],
            "tax_rate": ["9", "9"],
            "tax_amount": ["9", "9"],
            "taxable_base": ["100", "100"],
        })

        self.assertEqual(response.status_code, 302)
        self.assertEqual(response.headers["Location"], "/invoices")
        approved = db.q("select decision from invoices where id=?", (invoice_id,), one=True)
        self.assertEqual(approved["decision"], "approved")

    def test_edit_page_prefills_inferred_tax_mode_and_taxable_base(self):
        invoice = dict(self.invoice)
        invoice["tax_inclusive"] = None
        invoice["tax_components"] = [{"name": "VAT", "rate": 18, "amount": 18}]
        invoice_id = app.save_invoice(None, invoice, source="manual")

        response = self.client.get(f"/invoices/{invoice_id}")
        body = response.get_data(as_text=True)

        self.assertEqual(response.status_code, 200)
        self.assertIn('<option value="false" selected>No</option>', body)
        self.assertIn('name="taxable_base" type="number" step="any" min="0" value="100.00"', body)
        self.assertIn('<details class="invoice-more-fields">', body)
        self.assertNotIn(">Exchange rate<", body)

    def test_save_button_precedes_reextract_so_enter_saves_edits(self):
        doc_id = db.ex(
            "insert into documents(filename,stored_name,ext,doc_type,status,pages,text,uploaded_at) values(?,?,?,?,?,?,?,?)",
            ("inv.pdf", "inv.pdf", "pdf", "Invoice", "Processed", 1, "Invoice", "2026-12-05"),
        )
        with patch.object(app.ai, "explain_invoice", return_value="Review calculations."):
            invoice_id = app.save_invoice(doc_id, self.invoice, source="ai")

        body = self.client.get(f"/invoices/{invoice_id}").get_data(as_text=True)
        save_pos = body.find('name="action" value="save"')
        reextract_pos = body.find('name="action" value="reextract"')
        self.assertNotEqual(save_pos, -1)
        self.assertNotEqual(reextract_pos, -1)
        self.assertLess(save_pos, reextract_pos)

    def test_check_invoice_preselects_and_analyzes_existing_document(self):
        doc_id = db.ex(
            "insert into documents(filename,stored_name,ext,doc_type,status,pages,text,uploaded_at) values(?,?,?,?,?,?,?,?)",
            ("existing.pdf", "existing.pdf", "pdf", "Invoice", "Processed", 1,
             "Invoice No: EXT-10\nVendor: Existing Co\nInvoice Date: 2026-12-01\nSubtotal: 100\nTotal: 100", "2026-12-05"),
        )
        get_resp = self.client.get(f"/check-invoice?doc={doc_id}")
        body = get_resp.get_data(as_text=True)
        self.assertEqual(get_resp.status_code, 200)
        self.assertIn('name="mode" value="existing"', body)
        self.assertIn(f'<option value="{doc_id}" selected>existing.pdf</option>', body)

        with patch.object(app.pdf_processor, "extract_pdf_tables", return_value=[]), patch.object(
            app.ai, "generate", return_value=None
        ), patch.object(app.ai, "explain_invoice", return_value="Checked existing file."):
            post_resp = self.client.post("/check-invoice", data={"mode": "existing", "doc_id": str(doc_id)})
        self.assertEqual(post_resp.status_code, 302)
        invoice = db.q("select invoice_number from invoices where document_id=?", (doc_id,), one=True)
        self.assertEqual(invoice["invoice_number"], "EXT-10")

    def test_invoice_detail_highlights_invoices_nav_and_opens_original_in_new_tab(self):
        doc_id = db.ex(
            "insert into documents(filename,stored_name,ext,doc_type,status,pages,text,uploaded_at) values(?,?,?,?,?,?,?,?)",
            ("orig.pdf", "orig.pdf", "pdf", "Invoice", "Processed", 1, "Invoice", "2026-12-05"),
        )
        with patch.object(app.ai, "explain_invoice", return_value="Review calculations."):
            invoice_id = app.save_invoice(doc_id, self.invoice, source="ai")

        body = self.client.get(f"/invoices/{invoice_id}").get_data(as_text=True)
        self.assertIn('<a href="/invoices" class="on">', body)
        self.assertNotIn('<a href="/check-invoice" class="on">', body)
        self.assertIn(f'href="/documents/{doc_id}/view" target="_blank"', body)


if __name__ == "__main__":
    unittest.main()
