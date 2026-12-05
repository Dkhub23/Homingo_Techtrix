import json
import os
import sys
import tempfile
import types
import unittest
import zipfile
from unittest.mock import Mock, patch

import app
import config
from database import db
from services import document_classifier, gemini_service, pdf_processor
from tests.test_support import AuthenticatedWorkspaceTestCase


class PhaseTwoFeatureTests(AuthenticatedWorkspaceTestCase):
    def setUp(self):
        super().setUp()

    def create_document(self, pages=None, text=""):
        stored_name = "source.pdf"
        with open(os.path.join(config.UPLOAD_DIR, stored_name), "wb") as stream:
            stream.write(b"%PDF-test")
        document_id = db.ex(
            "insert into documents(filename,stored_name,ext,doc_type,status,pages,text,uploaded_at)"
            " values(?,?,?,?,?,?,?,?)",
            ("source.pdf", stored_name, "pdf", "Agreement", "Processed", len(pages or []), text, "2026-11-28 10:00"),
        )
        for page_number, page_text in enumerate(pages or [], 1):
            db.ex(
                "insert into document_pages(document_id,page_number,text) values(?,?,?)",
                (document_id, page_number, page_text),
            )
        return document_id

    def test_extract_pages_preserves_pdf_page_boundaries(self):
        class FakePage:
            def __init__(self, text):
                self.text = text

            def get_text(self, sort=False):
                return self.text

        class FakeDocument:
            def __init__(self):
                self.pages = [
                    FakePage("First page contains enough searchable invoice text."),
                    FakePage("Second page contains another searchable source line."),
                ]

            def __enter__(self):
                return self

            def __exit__(self, exc_type, exc_value, traceback):
                return False

            def __iter__(self):
                return iter(self.pages)

            def __getitem__(self, index):
                return self.pages[index]

            def __len__(self):
                return len(self.pages)

        with patch.dict(sys.modules, {"pymupdf": types.SimpleNamespace(open=lambda path: FakeDocument())}):
            pages = pdf_processor.extract_pages("unused.pdf", "pdf")

        self.assertEqual(len(pages), 2)
        self.assertIn("First page", pages[0])
        self.assertIn("Second page", pages[1])

    def test_docx_extracts_paragraph_and_table_text(self):
        document_xml = (
            '<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main">'
            '<w:body><w:p><w:r><w:t>Invoice Number: DOCX-1</w:t></w:r></w:p>'
            '<w:tbl><w:tr><w:tc><w:p><w:r><w:t>Subtotal</w:t></w:r></w:p></w:tc>'
            '<w:tc><w:p><w:r><w:t>100.00</w:t></w:r></w:p></w:tc></w:tr></w:tbl>'
            '<w:sectPr/></w:body></w:document>'
        )
        with tempfile.TemporaryDirectory() as directory:
            path = os.path.join(directory, "invoice.docx")
            with zipfile.ZipFile(path, "w") as archive:
                archive.writestr("word/document.xml", document_xml)

            pages = pdf_processor.extract_pages(path, "docx")

        self.assertIn("Invoice Number: DOCX-1", pages[0])
        self.assertIn("Subtotal | 100.00", pages[0])

    def test_xls_uses_legacy_excel_engine(self):
        frame = Mock()
        frame.to_string.return_value = "Amount\n100.00"
        with patch("pandas.read_excel", return_value=frame) as read_excel:
            pages = pdf_processor.extract_pages("invoice.xls", "xls")

        read_excel.assert_called_once_with("invoice.xls", engine="xlrd")
        self.assertIn("100.00", pages[0])

    def test_legacy_doc_without_antiword_has_actionable_error(self):
        with patch.object(pdf_processor.config, "ANTIWORD_CMD", ""), patch.object(
            pdf_processor.shutil, "which", return_value=None
        ):
            with self.assertRaisesRegex(ValueError, "Antiword installed"):
                pdf_processor.extract_pages("invoice.doc", "doc")

    def test_bill_classifier_recognizes_non_gst_billing_types(self):
        self.assertEqual(document_classifier.classify("Electricity bill meter reading kWh"), "Electricity Bill")
        self.assertEqual(document_classifier.classify("Restaurant table no 4 tip amount"), "Restaurant Bill")
        self.assertEqual(document_classifier.classify("Purchase order PO number delivery date"), "Purchase Order")

    def test_missing_pytesseract_dependency_is_reported(self):
        with patch.dict(sys.modules, {"pytesseract": None}):
            with self.assertRaisesRegex(pdf_processor.OCRUnavailableError, "Install pytesseract"):
                pdf_processor._ocr(object())

    def test_missing_tesseract_binary_is_reported(self):
        error_type = type("TesseractNotFoundError", (RuntimeError,), {})
        fake_pytesseract = types.SimpleNamespace(
            pytesseract=types.SimpleNamespace(tesseract_cmd=None, TesseractNotFoundError=error_type),
            Output=types.SimpleNamespace(DICT="dict"),
            image_to_data=Mock(side_effect=error_type("not found")),
        )
        with patch.dict(sys.modules, {"pytesseract": fake_pytesseract}):
            with self.assertRaisesRegex(pdf_processor.OCRUnavailableError, "not available on PATH"):
                pdf_processor._ocr(object())

    def test_ocr_rechecks_currency_prefixed_money_tokens(self):
        class FakeImage:
            width = 120
            height = 30

            def crop(self, bounds):
                return self

            def resize(self, size, resample):
                return self

        fake_pytesseract = types.SimpleNamespace(
            pytesseract=types.SimpleNamespace(tesseract_cmd=None),
            Output=types.SimpleNamespace(DICT="dict"),
            image_to_data=Mock(return_value={
                "text": ["Service", "charge", "244.00"],
                "left": [0, 30, 75],
                "top": [5, 5, 5],
                "width": [25, 40, 35],
                "height": [12, 12, 12],
                "block_num": [1, 1, 1],
                "par_num": [1, 1, 1],
                "line_num": [1, 1, 1],
            }),
            image_to_string=Mock(return_value="44.00"),
        )
        with patch.dict(sys.modules, {"pytesseract": fake_pytesseract}), patch.object(
            pdf_processor.config, "TESSERACT_CMD", "tesseract.exe"
        ):
            text = pdf_processor._ocr(FakeImage())

        self.assertEqual(text, "Service charge 44.00")

    def test_tesseract_is_discovered_from_standard_windows_install_path(self):
        error_type = type("TesseractNotFoundError", (RuntimeError,), {})
        fake_pytesseract = types.SimpleNamespace(
            pytesseract=types.SimpleNamespace(tesseract_cmd=None, TesseractNotFoundError=error_type),
            Output=types.SimpleNamespace(DICT="dict"),
            image_to_data=Mock(return_value={
                "text": ["recognized", "receipt"],
                "left": [0, 60],
                "top": [0, 0],
                "width": [50, 50],
                "height": [12, 12],
                "block_num": [1, 1],
                "par_num": [1, 1],
                "line_num": [1, 1],
            }),
            image_to_string=Mock(return_value="recognized receipt"),
        )
        expected_path = os.path.join(r"C:\OCR", "Tesseract-OCR", "tesseract.exe")
        with patch.dict(sys.modules, {"pytesseract": fake_pytesseract}), patch.object(
            pdf_processor.config, "TESSERACT_CMD", ""
        ), patch.object(
            pdf_processor.shutil, "which", return_value=None
        ), patch.dict(
            os.environ, {"ProgramFiles": r"C:\OCR"}
        ), patch.object(
            pdf_processor.os.path, "isfile", side_effect=lambda path: path == expected_path
        ):
            result = pdf_processor._ocr(object())

        self.assertEqual(result, "recognized receipt")
        self.assertEqual(fake_pytesseract.pytesseract.tesseract_cmd, expected_path)

    def test_reprocessing_replaces_page_text_and_document_deletion_cleans_pages(self):
        document_id = self.create_document(["Old page text"])
        document = db.q("select * from documents where id=?", (document_id,), one=True)
        with patch.object(pdf_processor, "extract_pages", return_value=["Refreshed page text"]):
            app.reprocess_document(document)

        pages = db.q("select page_number,text from document_pages where document_id=?", (document_id,))
        self.assertEqual([(row["page_number"], row["text"]) for row in pages], [(1, "Refreshed page text")])
        self.client.post(f"/documents/{document_id}/delete")
        self.assertEqual(db.q("select * from document_pages where document_id=?", (document_id,)), [])

    def test_low_confidence_is_saved_as_review_and_field_sources_render(self):
        document_id = self.create_document(["Vendor ACME", "Invoice total 118.00"])
        invoice_data = {
            "invoice_number": "P2-001",
            "vendor": "ACME",
            "invoice_date": "2026-11-28",
            "due_date": "2026-12-10",
            "subtotal": 100,
            "tax": 18,
            "total": 118,
            "confidence": "low",
            "field_sources": {"total": [2, 99]},
        }
        with patch.object(app.ai, "explain_invoice", return_value="Review this extraction."):
            invoice_id = app.save_invoice(document_id, invoice_data)

        invoice = db.q("select status,confidence,field_sources,checks from invoices where id=?", (invoice_id,), one=True)
        self.assertEqual(invoice["status"], "Review")
        self.assertEqual(invoice["confidence"], "low")
        self.assertEqual(app.fromjson(invoice["field_sources"])["total"], [2])
        response = self.client.get(f"/invoices/{invoice_id}")
        body = response.get_data(as_text=True)
        self.assertEqual(response.status_code, 200)
        self.assertIn("Extraction: Low", body)
        self.assertIn("#page=2", body)
        self.assertIn("Extraction confidence", body)

    def test_reextract_fills_existing_invoice_from_multiline_source(self):
        page_text = (
            "SAMPLE INVOICE\n"
            "From:\n"
            "Demo Services Pvt Ltd (fictional)\n"
            "Invoice No:\n"
            "INV-TEST-0001\n"
            "Date:\n"
            "28-Nov-2026\n"
            "Due date:\n"
            "12-Dec-2026\n"
            "#\n"
            "Description\n"
            "SAC\n"
            "Qty\n"
            "Rate (INR)\n"
            "Amount (INR)\n"
            "1\n"
            "Website design (5 pages)\n"
            "998314\n"
            "1\n"
            "15,000.00\n"
            "15,000.00\n"
            "Subtotal\n"
            "27,000.00\n"
            "CGST 9%\n"
            "2,430.00\n"
            "SGST 9%\n"
            "2,430.00\n"
            "TOTAL\n"
            "31,860.00"
        )
        document_id = self.create_document([page_text], page_text)
        invoice_id = app.save_invoice(document_id, {
            "invoice_number": None,
            "vendor": None,
            "invoice_date": None,
            "due_date": None,
            "subtotal": None,
            "tax": None,
            "total": None,
            "line_items": [],
        }, source="manual")
        partial_ai_result = {
            "invoice_number": None,
            "vendor": None,
            "invoice_date": None,
            "due_date": None,
            "subtotal": None,
            "tax": None,
            "total": None,
            "line_items": [],
            "field_sources": {},
        }
        with patch.object(app.pdf_processor, "extract_pdf_tables", return_value=[]), patch.object(
            app.ai, "generate", side_effect=[json.dumps(partial_ai_result), None]
        ):
            response = self.client.post(f"/invoices/{invoice_id}", data={"action": "reextract"})
        self.assertEqual(response.status_code, 302)

        invoice = db.q(
            "select invoice_number,vendor,invoice_date,due_date,subtotal,tax,total from invoices where id=?",
            (invoice_id,),
            one=True,
        )
        self.assertEqual(invoice["invoice_number"], "INV-TEST-0001")
        self.assertEqual(invoice["vendor"], "Demo Services Pvt Ltd (fictional)")
        self.assertEqual(invoice["invoice_date"], "2026-11-28")
        self.assertEqual(invoice["due_date"], "2026-12-12")
        self.assertEqual(invoice["subtotal"], 27000)
        self.assertEqual(invoice["tax"], 4860)
        self.assertEqual(invoice["total"], 31860)
        line_items = db.q("select line_items from invoices where id=?", (invoice_id,), one=True)
        self.assertEqual(json.loads(line_items["line_items"]), [
            {
                "description": "Website design (5 pages)",
                "quantity": "1",
                "rate": "15000.00",
                "amount": "15000.00",
                "item_code": "998314",
                "discount_amount": None,
                "additional_charge": None,
                "tax_amount": None,
                "tax_rate": None,
            },
        ])

        response = self.client.get(f"/invoices/{invoice_id}")
        body = response.get_data(as_text=True)
        self.assertEqual(response.status_code, 200)
        self.assertIn('name="invoice_number" value="INV-TEST-0001"', body)
        self.assertIn('name="vendor" value="Demo Services Pvt Ltd (fictional)"', body)
        self.assertIn("Re-extract from original", body)
        self.assertNotIn("What to check", body)

    def test_document_assistant_returns_page_specific_sources(self):
        document_id = self.create_document(
            ["First page text not relevant.", "Payment is due within 30 days."]
        )
        with patch.object(app.ai, "doc_action", return_value="Payment is due within 30 days. [Page 2]"):
            response = self.client.post(
                "/api/assistant",
                json={"doc_id": document_id, "action": "summarize"},
            )

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json["sources"][0]["page"], 2)
        self.assertIn("Payment is due", response.json["sources"][0]["excerpt"])
        self.assertTrue(response.json["sources"][0]["url"].endswith("#page=2"))

    def test_analytics_include_expenses_documents_and_task_types(self):
        document_id = self.create_document(["Source page"])
        db.ex(
            "insert into expenses(document_id,merchant,date,amount,category,created_at)"
            " values(?,?,?,?,?,?)",
            (document_id, "Cafe", "2026-11-28", 25, "Food", "2026-11-28 10:00"),
        )
        db.ex(
            "insert into ai_tasks(task_type,title,document_id,status,created_at)"
            " values(?,?,?,?,?)",
            ("Document analysis", "Summarize source", document_id, "Completed", "2026-11-28 10:00"),
        )

        response = self.client.get("/reports?tab=insights")
        body = response.get_data(as_text=True)

        self.assertEqual(response.status_code, 200)
        self.assertIn("Expense totals by category", body)
        self.assertIn("Documents by type", body)
        self.assertIn("Document processing status", body)
        self.assertIn("Tasks by type", body)

    def test_multilingual_document_prompt_requests_page_citations(self):
        with patch("services.gemini_service.generate", return_value="ગુજરાતી સારાંશ [Page 1]") as generate:
            result = gemini_service.doc_action("[Page 1]\nસેવા કરાર", "summarize", lang="Gujarati")

        self.assertEqual(result, "ગુજરાતી સારાંશ [Page 1]")
        prompt = generate.call_args.args[0]
        self.assertIn("Respond in Gujarati", prompt)
        self.assertIn("Cite the supporting source page inline", prompt)

    def test_files_tab_opens_file_detail_panel_and_provides_new_tab_link(self):
        document_id = self.create_document(["Sample page"])
        response = self.client.get("/invoices?tab=files")
        body = response.get_data(as_text=True)
        self.assertEqual(response.status_code, 200)
        self.assertIn(f'href="/invoices?tab=files&amp;doc={document_id}&amp;q=">Open file</a>', body)
        self.assertIn(f'href="/documents/{document_id}/view?q=" target="_blank"', body)

        detail_response = self.client.get(f"/invoices?tab=files&doc={document_id}")
        detail_body = detail_response.get_data(as_text=True)
        self.assertEqual(detail_response.status_code, 200)
        self.assertIn("Re-process text and page references", detail_body)
        self.assertIn("Delete file", detail_body)

    def test_documents_needs_ocr_redirect_preserves_status_filter(self):
        self.create_document(["Readable text"])
        db.ex(
            "insert into documents(filename,stored_name,ext,doc_type,status,pages,text,uploaded_at) values(?,?,?,?,?,?,?,?)",
            ("unreadable_scan.pdf", "scan.pdf", "pdf", "Other", "Needs OCR", 1, "", "2026-12-05"),
        )
        response = self.client.get("/documents?status=Needs+OCR", follow_redirects=True)
        body = response.get_data(as_text=True)
        self.assertEqual(response.status_code, 200)
        self.assertIn("unreadable_scan.pdf", body)
        self.assertNotIn("source.pdf", body)


if __name__ == "__main__":
    unittest.main()
