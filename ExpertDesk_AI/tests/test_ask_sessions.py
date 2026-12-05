import unittest
from unittest.mock import patch

import app
from database import db
from tests.test_support import AuthenticatedWorkspaceTestCase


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
