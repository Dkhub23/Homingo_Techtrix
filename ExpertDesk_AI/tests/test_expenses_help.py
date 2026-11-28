import os
import tempfile
import unittest

import app
import config
from database import db


class ExpenseAndHelpTests(unittest.TestCase):
    def setUp(self):
        self.original_db_path = config.DB_PATH
        self.temp_dir = tempfile.TemporaryDirectory()
        config.DB_PATH = os.path.join(self.temp_dir.name, "features.db")
        db.init_db()
        self.client = app.app.test_client()

    def tearDown(self):
        config.DB_PATH = self.original_db_path
        self.temp_dir.cleanup()

    def test_expenses_page_shows_empty_state_and_add_workflow(self):
        response = self.client.get("/expenses")
        body = response.get_data(as_text=True)
        self.assertEqual(response.status_code, 200)
        self.assertIn("Track receipts", body)
        self.assertIn("Upload receipt", body)
        self.assertIn("Generate expense report", body)

    def test_manual_expense_can_be_added_updated_and_deleted(self):
        response = self.client.post("/expenses/add", data={
            "mode": "manual",
            "merchant": "Cloud host",
            "date": "2026-11-28",
            "amount": "250",
            "category": "Software",
            "payment_method": "Card",
        }, follow_redirects=True)
        self.assertEqual(response.status_code, 200)
        expense = db.q("select * from expenses limit 1", one=True)
        self.assertIsNotNone(expense)
        self.assertEqual(expense["category"], "Software")

        self.client.post(f"/expenses/{expense['id']}/update", data={"category": "Office supplies"})
        updated = db.q("select category from expenses where id=?", (expense["id"],), one=True)
        self.assertEqual(updated["category"], "Office supplies")

        self.client.post(f"/expenses/{expense['id']}/delete")
        self.assertIsNone(db.q("select id from expenses where id=?", (expense["id"],), one=True))

    def test_help_and_api_settings_pages_render(self):
        help_response = self.client.get("/help")
        api_response = self.client.get("/settings?tab=api")
        self.assertEqual(help_response.status_code, 200)
        self.assertIn("Privacy and limitations", help_response.get_data(as_text=True))
        self.assertEqual(api_response.status_code, 200)
        self.assertIn("API configuration", api_response.get_data(as_text=True))

    def test_home_page_has_dashboard_entry_and_dashboard_is_separate(self):
        home_response = self.client.get("/")
        dashboard_response = self.client.get("/dashboard")
        home_body = home_response.get_data(as_text=True)

        self.assertEqual(home_response.status_code, 200)
        self.assertIn("ExpertDesk AI", home_body)
        self.assertIn("href=\"/dashboard\"", home_body)
        self.assertEqual(home_body.count('href="/dashboard"'), 1)
        self.assertNotIn("href=\"/expenses\"", home_body)
        self.assertNotIn("href=\"/invoices\"", home_body)
        self.assertNotIn("href=\"/ask\"", home_body)
        self.assertEqual(dashboard_response.status_code, 200)
        dashboard_body = dashboard_response.get_data(as_text=True)
        self.assertIn("Today's check-in", dashboard_body)
        self.assertIn(">Dashboard</span>", dashboard_body)


if __name__ == "__main__":
    unittest.main()
