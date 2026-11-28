import os
import sys
import types
import unittest
from unittest.mock import Mock, patch

import app
import config
from database import db
from services import gemini_service, pdf_processor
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

            def get_text(self):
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

        with patch.dict(sys.modules, {"fitz": types.SimpleNamespace(open=lambda path: FakeDocument())}):
            pages = pdf_processor.extract_pages("unused.pdf", "pdf")

        self.assertEqual(len(pages), 2)
        self.assertIn("First page", pages[0])
        self.assertIn("Second page", pages[1])

    def test_missing_pytesseract_dependency_is_reported(self):
        with patch.dict(sys.modules, {"pytesseract": None}):
            with self.assertRaisesRegex(pdf_processor.OCRUnavailableError, "Install pytesseract"):
                pdf_processor._ocr(object())

    def test_missing_tesseract_binary_is_reported(self):
        error_type = type("TesseractNotFoundError", (RuntimeError,), {})
        fake_pytesseract = types.SimpleNamespace(
            pytesseract=types.SimpleNamespace(tesseract_cmd=None, TesseractNotFoundError=error_type),
            image_to_string=Mock(side_effect=error_type("not found")),
        )
        with patch.dict(sys.modules, {"pytesseract": fake_pytesseract}):
            with self.assertRaisesRegex(pdf_processor.OCRUnavailableError, "not available on PATH"):
                pdf_processor._ocr(object())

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


if __name__ == "__main__":
    unittest.main()
