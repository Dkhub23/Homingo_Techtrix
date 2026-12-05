import unittest
from unittest.mock import patch
import json
import os

import app
from database import db
from tests.test_support import AuthenticatedWorkspaceTestCase
from services.chat_formatting import render_markdown


class AskChatSessionTests(AuthenticatedWorkspaceTestCase):
    def create_session(self, title):
        timestamp = "2026-11-27 10:00"
        return db.ex(
            "insert into chat_sessions(title,created_at,updated_at) values(?,?,?)",
            (title, timestamp, timestamp),
        )

    def test_selected_session_renders_only_its_messages_and_recent_chats(self):
        selected = self.create_session("Review Vendor C")
        other = self.create_session("Check totals")
        db.ex(
            "insert into messages(role,content,created_at,session_id) values(?,?,?,?)",
            ("user", "Question for selected chat", "2026-11-27 10:01", selected),
        )
        db.ex(
            "insert into messages(role,content,created_at,session_id) values(?,?,?,?)",
            ("user", "Question from other chat", "2026-11-27 10:02", other),
        )

        response = self.client.get(f"/ask?session_id={selected}")
        body = response.get_data(as_text=True)
        self.assertEqual(response.status_code, 200)
        self.assertIn("Question for selected chat", body)
        self.assertNotIn("Question from other chat", body)
        self.assertIn("Review Vendor C", body)
        self.assertIn("Check totals", body)
        self.assertIn('aria-label="Delete chat: Review Vendor C"', body)

    def test_new_chat_creates_and_opens_an_empty_session(self):
        response = self.client.get("/ask?new=1", follow_redirects=True)
        session = db.q("select id,title from chat_sessions order by id desc limit 1", one=True)

        self.assertEqual(response.status_code, 200)
        self.assertEqual(session["title"], "New chat")
        self.assertIn(f'data-session-id="{session["id"]}"', response.get_data(as_text=True))

    def test_deleting_another_chat_preserves_the_active_chat(self):
        active = self.create_session("Keep this chat")
        deleted = self.create_session("Delete this chat")
        db.ex(
            "insert into messages(role,content,created_at,session_id) values(?,?,?,?)",
            ("user", "This history should be removed.", "2026-11-27 10:01", deleted),
        )

        response = self.client.post(
            f"/ask/{deleted}/delete",
            data={"active_session_id": str(active)},
        )

        self.assertEqual(response.status_code, 302)
        self.assertIn(f"session_id={active}", response.headers["Location"])
        self.assertIsNone(db.q("select id from chat_sessions where id=?", (deleted,), one=True))
        self.assertEqual(db.q("select count(*) as count from messages where session_id=?", (deleted,), one=True)["count"], 0)
        self.assertIsNotNone(db.q("select id from chat_sessions where id=?", (active,), one=True))

    def test_deleting_the_last_active_chat_opens_a_new_empty_chat(self):
        deleted = self.create_session("Only chat")
        db.ex(
            "insert into messages(role,content,created_at,session_id) values(?,?,?,?)",
            ("user", "Remove this history.", "2026-11-27 10:01", deleted),
        )

        response = self.client.post(
            f"/ask/{deleted}/delete",
            data={"active_session_id": str(deleted)},
        )
        current = db.q("select id,title from chat_sessions", one=True)

        self.assertEqual(response.status_code, 302)
        self.assertEqual(current["title"], "New chat")
        self.assertEqual(db.q("select count(*) as count from messages", one=True)["count"], 0)
        self.assertIn(f"session_id={current['id']}", response.headers["Location"])

    @patch("app.ai.chat", return_value="A session-scoped answer.")
    def test_api_uses_only_the_selected_sessions_history(self, chat):
        old_session = self.create_session("Previous chat")
        selected_session = self.create_session("Current chat")
        db.ex(
            "insert into messages(role,content,created_at,session_id) values(?,?,?,?)",
            ("user", "Old conversation", "2026-11-27 10:01", old_session),
        )

        response = self.client.post(
            "/api/chat",
            json={"message": "Current question", "session_id": selected_session},
        )
        self.assertEqual(response.status_code, 200)
        self.assertEqual(chat.call_args.args[0], [])
        stored = db.q("select role,content,session_id from messages order by id")
        self.assertEqual([row["session_id"] for row in stored], [old_session, selected_session, selected_session])

    @patch(
        "app.ai.chat",
        return_value=(
            "## Total\n\n**$5** <img src=x onerror=alert(1)>\n\n"
            "| Invoice | Total |\n| --- | ---: |\n| A-1 | $5 |"
        ),
    )
    def test_api_returns_sanitized_markdown_for_new_answers(self, chat):
        session_id = self.create_session("Markdown")
        response = self.client.post(
            "/api/chat",
            json={"message": "Show the total", "session_id": session_id},
        )

        self.assertEqual(response.status_code, 200)
        self.assertIn("<h2>Total</h2>", response.json["reply_html"])
        self.assertIn("<strong>$5</strong>", response.json["reply_html"])
        self.assertIn("<table>", response.json["reply_html"])
        self.assertNotIn("<img", response.json["reply_html"])
        self.assertNotIn("onerror", response.json["reply_html"])

    def test_saved_assistant_markdown_is_rendered_without_unsafe_html(self):
        session_id = self.create_session("Saved response")
        db.ex(
            "insert into messages(role,content,created_at,session_id) values(?,?,?,?)",
            (
                "assistant",
                "# Saved answer\n\n**Important** <script>alert(1)</script><img src=x onerror=alert(1)>",
                "2026-11-27 10:01",
                session_id,
            ),
        )

        response = self.client.get(f"/ask?session_id={session_id}")
        body = response.get_data(as_text=True)

        self.assertEqual(response.status_code, 200)
        self.assertIn("<h1>Saved answer</h1>", body)
        self.assertIn("<strong>Important</strong>", body)
        self.assertNotIn("<script>", body)
        self.assertNotIn("<img", body)
        self.assertNotIn("onerror", body)

    @patch("app.ai.chat")
    def test_chat_totals_use_decimal_and_keep_currencies_and_decisions_separate(self, chat):
        session_id = self.create_session("Currency totals")
        invoices = [
            ("USD approved", "2026-01-02", 100.10, "approved", "USD"),
            ("EUR approved", "2026-02-03", 200.20, "approved", "EUR"),
            ("USD pending", "2026-03-04", 10.00, "pending", "USD"),
            ("EUR rejected", "2026-04-05", 20.00, "rejected", "EUR"),
        ]
        for number, invoice_date, total, decision, currency in invoices:
            db.ex(
                "insert into invoices(invoice_number,invoice_date,total,status,decision,created_at,invoice_data) "
                "values(?,?,?,?,?,?,?)",
                (
                    number,
                    invoice_date,
                    total,
                    "Verified" if decision == "approved" else "Review",
                    decision,
                    invoice_date,
                    json.dumps({"currency": currency}),
                ),
            )
        chat.return_value = "The stored totals are separated by currency."

        response = self.client.post(
            "/api/chat",
            json={"message": "Summarize invoices", "session_id": session_id},
        )
        context = chat.call_args.args[2]

        self.assertEqual(response.status_code, 200)
        self.assertIn("Summary date range: 2026-01-02 through 2026-04-05.", context)
        self.assertIn("Approved invoices (2 records)", context)
        self.assertIn("USD: 100.10", context)
        self.assertIn("EUR: 200.20", context)
        self.assertIn("Pending invoices (1 records)", context)
        self.assertIn("Rejected invoices (1 records)", context)
        self.assertNotIn("USD: 300.30", context)
        self.assertNotIn("EUR: 220.20", context)

    @patch("app.ai.chat")
    def test_failed_chat_can_retry_without_duplicating_the_user_message(self, chat):
        session_id = self.create_session("Retry")
        chat.side_effect = [app.ai.GeminiError("Service unavailable."), "Recovered answer."]
        payload = {"message": "Retry this question", "session_id": session_id}

        failed = self.client.post("/api/chat", json=payload)
        retried = self.client.post("/api/chat", json=payload)
        stored = db.q(
            "select role,content from messages where session_id=? order by id",
            (session_id,),
        )

        self.assertEqual(failed.status_code, 502)
        self.assertEqual(failed.json["error"], "Service unavailable.")
        self.assertEqual(retried.status_code, 200)
        self.assertEqual([message["role"] for message in stored], ["user", "assistant"])
        self.assertEqual(chat.call_args_list[1].args[0], [])

    def test_answer_pdf_is_generated_from_sanitized_markdown(self):
        task_id = app.log_task(
            "Chat",
            "Quarterly summary",
            status="Completed",
            result="# Summary\n\n**Approved:** 2 invoices\n\n| Currency | Total |\n| --- | ---: |\n| EUR | 25.00 |",
        )

        response = self.client.post(f"/api/assistant/report/{task_id}")
        report = db.q("select file_path from reports where kind='Chat' and related_id=?", (task_id,), one=True)

        self.assertEqual(response.status_code, 200)
        self.assertTrue(os.path.isfile(report["file_path"]))
        with open(report["file_path"], "rb") as pdf:
            self.assertTrue(pdf.read(5).startswith(b"%PDF-"))
        import pymupdf

        with pymupdf.open(report["file_path"]) as document:
            pdf_text = "\n".join(page.get_text() for page in document)
        self.assertIn("Approved", pdf_text)
        self.assertIn("EUR", pdf_text)

    def test_markdown_renderer_removes_script_and_javascript_links(self):
        rendered = str(render_markdown(
            "# Answer\n\n[Open](javascript:alert(1)) <svg onload=alert(1)>"
        ))

        self.assertIn("<h1>Answer</h1>", rendered)
        self.assertNotIn("javascript:", rendered)
        self.assertNotIn("<svg", rendered)
        self.assertNotIn("onload", rendered)

    def test_ask_with_doc_param_opens_document_mode_tab(self):
        doc_id = db.ex(
            "insert into documents(filename,stored_name,ext,doc_type,status,pages,text,uploaded_at) values(?,?,?,?,?,?,?,?)",
            ("guide.pdf", "guide.pdf", "pdf", "Policy", "Processed", 1, "Policy text", "2026-12-05"),
        )
        response = self.client.get(f"/ask?doc={doc_id}", follow_redirects=True)
        body = response.get_data(as_text=True)
        self.assertEqual(response.status_code, 200)
        self.assertIn('class="tp on" id="documentPane"', body)
        self.assertNotIn('class="tp on" id="chatPane"', body)
        self.assertIn(f'value="{doc_id}" data-type="Policy" selected', body)


if __name__ == "__main__":
    unittest.main()
