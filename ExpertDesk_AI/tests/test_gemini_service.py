import base64
import json
import unittest
from unittest.mock import Mock, patch

import requests

from services import gemini_service


class GeminiGenerateTests(unittest.TestCase):
    def setUp(self):
        self.api_key = gemini_service.config.GEMINI_API_KEY
        gemini_service.config.GEMINI_API_KEY = "test-key"

    def tearDown(self):
        gemini_service.config.GEMINI_API_KEY = self.api_key

    @patch("services.gemini_service.requests.post")
    def test_returns_generated_text(self, post):
        response = Mock()
        response.json.return_value = {"candidates": [{"content": {"parts": [{"text": "Hello"}]}}]}
        post.return_value = response

        self.assertEqual(gemini_service.generate("prompt"), "Hello")

    @patch("services.gemini_service.requests.post")
    def test_instructions_are_sent_in_prompt_not_as_developer_instruction(self, post):
        response = Mock()
        response.json.return_value = {"candidates": [{"content": {"parts": [{"text": "Hello"}]}}]}
        post.return_value = response

        gemini_service.generate("question", system="Be concise.")
        body = post.call_args.kwargs["json"]
        prompt = body["contents"][0]["parts"][0]["text"]
        self.assertNotIn("systemInstruction", body)
        self.assertIn("Be concise.", prompt)
        self.assertIn(gemini_service.SAFETY, prompt)
        self.assertIn("question", prompt)

    @patch("services.gemini_service.requests.post")
    def test_json_mode_does_not_override_model_temperature(self, post):
        response = Mock()
        response.json.return_value = {"candidates": [{"content": {"parts": [{"text": "{}"}]}}]}
        post.return_value = response

        self.assertEqual(gemini_service.generate("prompt", as_json=True), "{}")
        generation_config = post.call_args.kwargs["json"]["generationConfig"]
        self.assertEqual(generation_config, {"responseMimeType": "application/json"})

    @patch("services.gemini_service.requests.post")
    def test_media_is_sent_as_an_inline_mime_typed_part(self, post):
        response = Mock()
        response.json.return_value = {"candidates": [{"content": {"parts": [{"text": "{}"}]}}]}
        post.return_value = response

        gemini_service.generate_with_media("Read this bill.", b"image-bytes", "image/png", as_json=True)

        parts = post.call_args.kwargs["json"]["contents"][0]["parts"]
        self.assertIn("Read this bill.", parts[0]["text"])
        self.assertEqual(parts[1]["inlineData"]["mimeType"], "image/png")
        self.assertEqual(base64.b64decode(parts[1]["inlineData"]["data"]), b"image-bytes")

    def test_request_failure_is_explicit(self):
        with patch("services.gemini_service.requests.post", side_effect=requests.Timeout):
            with self.assertRaisesRegex(gemini_service.GeminiError, "Could not connect to Gemini \\(Timeout\\)"):
                gemini_service.generate("prompt")

    def test_chat_uses_the_professional_assistant_system_prompt(self):
        with patch("services.gemini_service.generate", return_value="Answer") as generate:
            result = gemini_service.chat([], "Question", "Stored records", "English")

        self.assertEqual(result, "Answer")
        self.assertEqual(generate.call_args.kwargs["system"], gemini_service.CHAT_SYSTEM_PROMPT)
        self.assertIn("<document>\nStored records\n</document>", generate.call_args.args[0])

    @patch("services.gemini_service.requests.post")
    def test_model_not_found_is_explicit(self, post):
        response = Mock()
        response.status_code = 404
        response.raise_for_status.side_effect = requests.HTTPError(response=response)
        post.return_value = response

        with self.assertRaisesRegex(gemini_service.GeminiError, "model .* was not found \\(HTTP 404\\)"):
            gemini_service.generate("prompt")

    @patch("services.gemini_service.requests.post")
    def test_bad_request_includes_provider_detail(self, post):
        response = Mock()
        response.status_code = 400
        response.json.return_value = {"error": {"message": "Invalid request configuration."}}
        response.raise_for_status.side_effect = requests.HTTPError(response=response)
        post.return_value = response

        with self.assertRaisesRegex(gemini_service.GeminiError, "Provider detail: Invalid request configuration"):
            gemini_service.generate("prompt")

    @patch("services.gemini_service.requests.post")
    def test_rate_limit_is_explicit(self, post):
        response = Mock()
        response.status_code = 429
        response.raise_for_status.side_effect = requests.HTTPError(response=response)
        post.return_value = response

        with self.assertRaisesRegex(gemini_service.GeminiError, "quota or request limit reached \\(HTTP 429\\)"):
            gemini_service.generate("prompt")

    @patch("services.gemini_service.requests.post")
    def test_invalid_provider_payload_is_explicit(self, post):
        response = Mock()
        response.json.return_value = {"candidates": []}
        post.return_value = response

        with self.assertRaisesRegex(gemini_service.GeminiError, "invalid response"):
            gemini_service.generate("prompt")

    @patch("services.gemini_service.requests.post")
    def test_invalid_json_is_reported_as_invalid_response(self, post):
        response = Mock()
        response.json.side_effect = ValueError("not JSON")
        post.return_value = response

        with self.assertRaisesRegex(gemini_service.GeminiError, "invalid response"):
            gemini_service.generate("prompt")


class InvoiceExtractionTests(unittest.TestCase):
    def test_ai_preserves_detailed_tax_and_charge_fields(self):
        response = json.dumps({
            "invoice_number": "USD-1",
            "vendor": "Example Vendor",
            "currency": "USD",
            "line_items": [{"description": "Work", "quantity": 2, "rate": 25, "amount": 50}],
            "subtotal": 50,
            "tax_components": [{"name": "Sales tax", "rate": 8, "amount": 4, "taxable_base": 50}],
            "total_tax": 4,
            "discount_amount": 0,
            "additional_charges": [{"name": "Shipping", "amount": 3}],
            "tax_inclusive": False,
            "total": 57,
        })

        with patch("services.gemini_service.generate", return_value=response):
            invoice = gemini_service.extract_invoice("Invoice data")

        self.assertEqual(invoice["line_items"][0]["rate"], 25)
        self.assertEqual(invoice["tax_components"][0]["taxable_base"], 50)
        self.assertEqual(invoice["additional_charges"], [{"name": "Shipping", "amount": 3}])
        self.assertEqual(invoice["currency"], "USD")

    def test_invoice_vision_extracts_from_original_image_when_text_is_empty(self):
        response = json.dumps({
            "invoice_number": "R-105",
            "vendor": "Sample Cafe",
            "subtotal": 100,
            "total_tax": 5,
            "total": 105,
            "line_items": [{"description": "Meal", "quantity": 1, "rate": 100, "amount": 100}],
            "confidence": "high",
        })
        with patch.object(gemini_service, "available", return_value=True), patch.object(
            gemini_service, "generate_with_media", return_value=response
        ) as generate_media:
            invoice = gemini_service.extract_invoice_with_media("", [], b"png-content", "image/png")

        self.assertEqual(invoice["invoice_number"], "R-105")
        self.assertEqual(invoice["vendor"], "Sample Cafe")
        self.assertNotIn("extraction_error", invoice)
        self.assertEqual(generate_media.call_args.args[1:], (b"png-content", "image/png"))

    def test_invoice_vision_line_items_are_not_overwritten_by_ocr_fallback(self):
        response = json.dumps({
            "invoice_number": "R-106",
            "vendor": "Sample Cafe",
            "line_items": [{"description": "Visible meal", "quantity": 1, "rate": 100, "amount": 100}],
        })
        ocr_fallback = gemini_service.regex_invoice("")
        ocr_fallback["line_items"] = [
            {"description": "OCR mistake", "quantity": 1, "rate": 999, "amount": 999}
        ]
        with patch.object(gemini_service, "available", return_value=True), patch.object(
            gemini_service, "generate_with_media", return_value=response
        ), patch.object(
            gemini_service, "regex_invoice", return_value=ocr_fallback
        ):
            invoice = gemini_service.extract_invoice_with_media(
                "OCR text", ["OCR text"], b"png-content", "image/png"
            )

        line_item = invoice["line_items"][0]
        self.assertEqual(line_item["description"], "Visible meal")
        self.assertEqual((line_item["quantity"], line_item["rate"], line_item["amount"]), (1, 100, 100))

    def test_invoice_vision_returns_actionable_warning_when_unconfigured(self):
        with patch.object(gemini_service, "available", return_value=False):
            invoice = gemini_service.extract_invoice_with_media("", [], b"png-content", "image/png")

        self.assertEqual(invoice["confidence"], "low")
        self.assertIn("Gemini Vision is not configured", invoice["extraction_error"])

    def test_regex_extracts_restaurant_receipt_fields(self):
        text = (
            "THE SAMPLE SPOON\n"
            "RESTAURANT RECEIPT - FICTIONAL TEST DATA\n"
            "Receipt No.\nSS-4582\n"
            "Date\n30-Nov-2026 1:15 PM\n"
            "ITEM QTY AMOUNT\n"
            "Paneer Tikka 1 ₹280.00\n"
            "Veg Thali 2 ₹500.00\n"
            "Masala Chaas 2 ₹100.00\n"
            "Subtotal ₹880.00\n"
            "Service charge (5%) ₹44.00\n"
            "CGST (2.5% of subtotal) ₹22.00\n"
            "SGST (2.5% of subtotal) ₹22.00\n"
            "Round-off ₹0.00\n"
            "GRAND TOTAL ₹968.00\n"
            "Paid by UPI ₹968.00\n"
            "Balance due ₹0.00"
        )

        invoice = gemini_service.regex_invoice(text)

        self.assertEqual(invoice["invoice_number"], "SS-4582")
        self.assertEqual(invoice["vendor"], "THE SAMPLE SPOON")
        self.assertEqual(invoice["invoice_date"], "2026-11-30")
        self.assertEqual(invoice["subtotal"], 880)
        self.assertEqual(invoice["total_tax"], 44)
        self.assertEqual(invoice["total"], 968)
        self.assertEqual(invoice["paid_amount"], 968)
        self.assertEqual(invoice["balance_due"], 0)
        self.assertEqual([item["amount"] for item in invoice["line_items"]], [280, 500, 100])
        self.assertEqual(invoice["currency"], "INR")

    def test_invoice_vision_failure_is_reported_instead_of_silent_empty_extraction(self):
        with patch.object(gemini_service, "available", return_value=True), patch.object(
            gemini_service,
            "generate_with_media",
            side_effect=gemini_service.GeminiError("Gemini service error (HTTP 503). Try again later."),
        ):
            invoice = gemini_service.extract_invoice_with_media("", [], b"png-content", "image/png")

        self.assertIn("HTTP 503", invoice["extraction_error"])
        self.assertEqual(invoice["confidence"], "low")
    def test_invoice_extraction_falls_back_when_gemini_times_out(self):
        text = "Invoice No: INV-442\nVendor: Northwind Office\nSubtotal: Rs. 100.00\nGrand Total: Rs. 118.00"

        with patch("services.gemini_service.generate", side_effect=gemini_service.GeminiError(
            "Could not connect to Gemini (ReadTimeout). Check the server connection and retry."
        )):
            invoice = gemini_service.extract_invoice(text, [text])

        self.assertEqual(invoice["invoice_number"], "INV-442")
        self.assertEqual(invoice["vendor"], "Northwind Office")
        self.assertEqual(invoice["subtotal"], 100)
        self.assertEqual(invoice["total"], 118)

    def test_invoice_explanation_falls_back_when_gemini_times_out(self):
        checks = [{"name": "Invoice total", "status": "fail", "message": "The total does not match."}]

        with patch("services.gemini_service.generate", side_effect=gemini_service.GeminiError(
            "Could not connect to Gemini (ReadTimeout). Check the server connection and retry."
        )):
            explanation = gemini_service.explain_invoice({"total": 118}, checks)

        self.assertIn("Review needed:", explanation)
        self.assertIn("Invoice total", explanation)

    def test_regex_extracts_common_invoice_fields(self):
        text = (
            "Vendor: Northwind Office\n"
            "Invoice No: INV-440\n"
            "Invoice Date: 24/11/2026\n"
            "Due Date: 05/12/2026\n"
            "Subtotal: Rs. 1,000.00\n"
            "GST: Rs. 180.00\n"
            "Grand Total: Rs. 1,180.00"
        )

        invoice = gemini_service.regex_invoice(text)

        self.assertEqual(invoice["invoice_number"], "INV-440")
        self.assertEqual(invoice["vendor"], "Northwind Office")
        self.assertEqual(invoice["invoice_date"], "2026-11-24")
        self.assertEqual(invoice["subtotal"], 1000)
        self.assertEqual(invoice["tax"], 180)
        self.assertEqual(invoice["total"], 1180)

    def test_regex_does_not_treat_labeled_invoice_fields_as_vendor(self):
        invoice = gemini_service.regex_invoice(
            "INVOICE\n"
            "Invoice No: INV-441\n"
            "Invoice Date: 24/11/2026\n"
            "Due Date: 05/12/2026\n"
            "Bill To: Northwind Office\n"
            "Subtotal: Rs. 1,000.00"
        )

        self.assertIsNone(invoice["vendor"])

    def test_regex_extracts_values_and_items_from_multiline_invoice_layout(self):
        text = (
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
            "2\n"
            "Website testing and QA\n"
            "998313\n"
            "10\n"
            "800.00\n"
            "8,000.00\n"
            "3\n"
            "Hosting setup (1 year)\n"
            "998315\n"
            "1\n"
            "4,000.00\n"
            "4,000.00\n"
            "Subtotal\n"
            "27,000.00\n"
            "CGST 9%\n"
            "2,430.00\n"
            "SGST 9%\n"
            "2,430.00\n"
            "TOTAL\n"
            "31,860.00"
        )

        invoice = gemini_service.regex_invoice(text)

        self.assertEqual(invoice["invoice_number"], "INV-TEST-0001")
        self.assertEqual(invoice["vendor"], "Demo Services Pvt Ltd (fictional)")
        self.assertEqual(invoice["invoice_date"], "2026-11-28")
        self.assertEqual(invoice["due_date"], "2026-12-12")
        self.assertEqual(invoice["subtotal"], 27000)
        self.assertEqual(invoice["tax"], 4860)
        self.assertEqual(invoice["total"], 31860)
        self.assertEqual(invoice["cgst_rate"], 9)
        self.assertEqual(invoice["cgst_amount"], 2430)
        self.assertEqual(invoice["sgst_rate"], 9)
        self.assertEqual(invoice["sgst_amount"], 2430)
        self.assertEqual(invoice["line_items"], [
            {"description": "Website design (5 pages)", "quantity": 1.0, "rate": 15000.0, "amount": 15000.0, "item_code": "998314"},
            {"description": "Website testing and QA", "quantity": 10.0, "rate": 800.0, "amount": 8000.0, "item_code": "998313"},
            {"description": "Hosting setup (1 year)", "quantity": 1.0, "rate": 4000.0, "amount": 4000.0, "item_code": "998315"},
        ])

    def test_ai_missing_fields_are_filled_from_document_text(self):
        page_text = (
            "Vendor: Northwind Office\n"
            "Invoice No: INV-440\n"
            "Invoice Date: 24/11/2026\n"
            "Due Date: 05/12/2026\n"
            "Subtotal: Rs. 1,000.00\n"
            "GST: Rs. 180.00\n"
            "Grand Total: Rs. 1,180.00"
        )
        response = json.dumps({
            "invoice_number": "AI-INV-440",
            "vendor": None,
            "invoice_date": None,
            "due_date": None,
            "subtotal": None,
            "tax": None,
            "total": None,
            "line_items": [],
            "field_sources": {},
        })

        with patch("services.gemini_service.generate", return_value=response):
            invoice = gemini_service.extract_invoice(page_text, [page_text])

        self.assertEqual(invoice["invoice_number"], "AI-INV-440")
        self.assertEqual(invoice["vendor"], "Northwind Office")
        self.assertEqual(invoice["invoice_date"], "2026-11-24")
        self.assertEqual(invoice["due_date"], "2026-12-05")
        self.assertEqual(invoice["subtotal"], 1000)
        self.assertEqual(invoice["tax"], 180)
        self.assertEqual(invoice["total"], 1180)
        self.assertEqual(invoice["field_sources"]["subtotal"], [1])


if __name__ == "__main__":
    unittest.main()
