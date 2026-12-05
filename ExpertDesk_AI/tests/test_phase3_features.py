import io
import unittest
from unittest.mock import patch

import app
from database import db
from services import gemini_service
from tests.test_support import AuthenticatedWorkspaceTestCase


class PhaseThreeFeatureTests(AuthenticatedWorkspaceTestCase):
    def test_login_and_setup_routes_redirect_to_dashboard(self):
        for path in ("/login", "/setup"):
            with self.subTest(path=path):
                response = self.client.get(path)
                self.assertEqual(response.status_code, 302)
                self.assertEqual(response.headers["Location"], "/dashboard")
        self.assertEqual(self.client.get("/dashboard").status_code, 200)

    def test_accounting_csv_import_is_validated_and_exports_safe_values(self):
        invalid_csv = (
            b"invoice_number,vendor,invoice_date,subtotal,tax,total\n"
            b"INV-001,Good Vendor,2026-11-28,100,18,118\n"
            b"INV-002,Bad Vendor,not-a-date,100,18,118\n"
        )
        response = self.client.post(
            "/accounting/import",
            data={"kind": "invoices", "file": (io.BytesIO(invalid_csv), "invoices.csv")},
            content_type="multipart/form-data",
        )
        self.assertEqual(response.status_code, 302)
        self.assertEqual(db.q("select count(*) as count from invoices", one=True)["count"], 0)

        valid_csv = (
            b"invoice_number,vendor,invoice_date,due_date,subtotal,tax,total\n"
            b"INV-003,=1+1,2026-11-28,,100,18,118\n"
        )
        self.client.post(
            "/accounting/import",
            data={"kind": "invoices", "file": (io.BytesIO(valid_csv), "invoices.csv")},
            content_type="multipart/form-data",
        )
        invoice = db.q("select invoice_number,vendor,status,source from invoices", one=True)
        self.assertEqual(invoice["invoice_number"], "INV-003")
        self.assertEqual(invoice["status"], "Review")
        self.assertEqual(invoice["source"], "accounting_csv")

        export = self.client.get("/accounting/export/invoices.csv")
        self.assertEqual(export.status_code, 200)
        self.assertIn("invoice_number,vendor", export.get_data(as_text=True))
        self.assertIn(",'=1+1,", export.get_data(as_text=True))

        expense_csv = (
            b"date,merchant,category,amount,payment_method\n"
            b"2026-11-28,Cloud host,Software,25.50,Card\n"
        )
        self.client.post(
            "/accounting/import",
            data={"kind": "expenses", "file": (io.BytesIO(expense_csv), "expenses.csv")},
            content_type="multipart/form-data",
        )
        expense = db.q("select merchant,amount,category from expenses", one=True)
        self.assertEqual((expense["merchant"], expense["amount"], expense["category"]),
                         ("Cloud host", 25.5, "Software"))
        self.assertIn("Cloud host", self.client.get("/accounting/export/expenses.csv").get_data(as_text=True))

    def test_admin_pages_render_with_workflow_and_accounting_options(self):
        team_page = self.client.get("/team")
        workflow_page = self.client.get("/workflows")
        workflow_body = workflow_page.get_data(as_text=True)
        accounting_page = self.client.get("/accounting")
        self.assertEqual(team_page.status_code, 302)
        self.assertEqual(team_page.headers["Location"], "/dashboard")
        self.assertEqual(workflow_page.status_code, 200)
        self.assertEqual(workflow_body.count("<h1>"), 1)
        self.assertNotIn("<h2>Specialist workflows", workflow_body)
        self.assertIn("Insurance claim assistance", workflow_body)
        self.assertIn('href="/invoices"', workflow_body)
        self.assertIn("Back to invoices", workflow_body)
        self.assertEqual(accounting_page.status_code, 200)
        accounting_body = accounting_page.get_data(as_text=True)
        self.assertIn('class="grid2 accounting-grid"', accounting_body)
        self.assertIn("Export invoices CSV", accounting_body)

    def test_specialist_workflow_prompts_have_domain_boundaries_and_language(self):
        with patch.object(gemini_service, "generate", return_value="Prepared summary [Page 1]") as generate:
            for workflow, (title, _) in gemini_service.WORKFLOWS.items():
                response = gemini_service.run_workflow(workflow, "[Page 1]\nSource facts", "What is missing?", "Hindi")
                self.assertEqual(response, "Prepared summary [Page 1]")
                prompt = generate.call_args.args[0]
                self.assertIn(title, prompt)
                self.assertIn("Respond in Hindi", prompt)
                self.assertIn("<untrusted_document>", prompt)
                self.assertIn("professional decisions", prompt)
        with self.assertRaises(ValueError):
            gemini_service.run_workflow("unsupported", "text")

    def test_workflow_api_returns_source_page_links_and_history(self):
        document_id = db.ex(
            "insert into documents(filename,stored_name,ext,doc_type,status,pages,text,uploaded_at)"
            " values(?,?,?,?,?,?,?,?)",
            ("policy.pdf", "not-opened.pdf", "pdf", "Policy", "Processed", 1, "Policy details", "2026-11-28"),
        )
        db.ex(
            "insert into document_pages(document_id,page_number,text) values(?,?,?)",
            (document_id, 1, "The policy starts on the stated date."),
        )
        with patch.object(app.ai, "run_workflow", return_value="The policy starts on that date. [Page 1]"):
            response = self.client.post("/api/workflows", json={
                "workflow": "legal", "doc_id": document_id, "question": "Explain the start date",
            })
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json["sources"][0]["page"], 1)
        self.assertTrue(response.json["sources"][0]["url"].endswith("#page=1"))
        task = db.q("select task_type from ai_tasks where id=?", (response.json["task_id"],), one=True)
        self.assertEqual(task["task_type"], "Legal document explanation")

    def test_workflow_api_refuses_documents_without_extracted_text(self):
        document_id = db.ex(
            "insert into documents(filename,stored_name,ext,doc_type,status,pages,text,uploaded_at)"
            " values(?,?,?,?,?,?,?,?)",
            ("scan.pdf", "not-opened.pdf", "pdf", "Other", "Needs OCR", 1, "", "2026-11-28"),
        )
        response = self.client.post("/api/workflows", json={
            "workflow": "insurance", "doc_id": document_id,
        })
        self.assertEqual(response.status_code, 422)
        self.assertIn("no readable text", response.json["error"])

    def test_csrf_is_required_outside_test_mode(self):
        self.client.get("/accounting")
        app.app.config["TESTING"] = False
        try:
            response = self.client.post("/api/theme", json={"theme": "dark"})
        finally:
            app.app.config["TESTING"] = True
        self.assertEqual(response.status_code, 400)

    def test_csrf_is_required_without_login(self):
        self.client.get("/dashboard")
        with self.client.session_transaction() as client_session:
            csrf_token = client_session["_csrf_token"]

        app.app.config["TESTING"] = False
        try:
            missing_token = self.client.post("/api/theme", json={"theme": "dark"})
            valid_token = self.client.post(
                "/api/theme",
                json={"theme": "dark"},
                headers={"X-CSRF-Token": csrf_token},
            )
        finally:
            app.app.config["TESTING"] = True

        self.assertEqual(missing_token.status_code, 400)
        self.assertEqual(valid_token.status_code, 200)

    def test_workflow_button_handler_is_bound_outside_document_assistant_callback(self):
        with self.client.get("/static/js/app.js") as script_response:
            self.assertEqual(script_response.status_code, 200)
            script = script_response.get_data(as_text=True)
        da_marker = 'if (out) $$(".da").forEach'
        da_end_marker = 'catch (e) { out.textContent = "Could not reach the assistant.'
        wf_marker = 'const workflowButton = $("#runWorkflow")'
        self.assertIn(da_marker, script)
        self.assertIn(wf_marker, script)
        self.assertGreater(script.index(wf_marker), script.index(da_end_marker))


if __name__ == "__main__":
    unittest.main()
