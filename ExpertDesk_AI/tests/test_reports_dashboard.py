import datetime as dt
import json
import unittest
from unittest.mock import patch

import app
from tests.test_support import AuthenticatedWorkspaceTestCase


class ReportsDashboardTests(AuthenticatedWorkspaceTestCase):
    def test_reports_route_renders_dashboard_and_filter(self):
        with patch("app.q", return_value=[]):
            response = self.client.get("/reports?period=7")

        self.assertEqual(response.status_code, 200)
        body = response.get_data(as_text=True)
        self.assertEqual(body.count('class="report-metric"'), 4)
        self.assertIn('option value="7" selected', body)
        self.assertIn("Most common problems", body)

    def test_period_summary_and_weekly_series_use_invoice_records(self):
        rows = [
            {
                "invoice_number": "INV-002",
                "vendor": "Current verified",
                "invoice_date": "2026-11-27",
                "total": 120,
                "status": "Verified",
                "checks": "[]",
                "created_at": "2026-11-27 10:00",
                "verified_at": "2026-11-27 10:02",
            },
            {
                "invoice_number": "INV-003",
                "vendor": "Needs review",
                "invoice_date": "2026-11-24",
                "total": 90,
                "status": "Review",
                "checks": json.dumps([{"name": "Totals do not match", "status": "fail"}]),
                "created_at": "2026-11-24 09:00",
                "verified_at": None,
            },
            {
                "invoice_number": "INV-001",
                "vendor": "Previous verified",
                "invoice_date": "2026-11-20",
                "total": 80,
                "status": "Verified",
                "checks": "[]",
                "created_at": "2026-11-20 10:00",
                "verified_at": "2026-11-20 10:04",
            },
        ]
        with patch("app.q", return_value=rows):
            dashboard = app._report_period_data("7", dt.datetime(2026, 11, 28, 12, 0))

        self.assertEqual(dashboard["metrics"][0]["value"], "2")
        self.assertEqual(dashboard["metrics"][1]["value"], "50%")
        self.assertEqual(dashboard["metrics"][2]["value"], "1")
        self.assertEqual(dashboard["metrics"][3]["value"], "2.0 min")
        self.assertEqual(dashboard["weekly"][-1]["verified"], 1)
        self.assertEqual(dashboard["weekly"][-1]["problems"], 1)
        self.assertEqual(dashboard["top_problems"][0]["label"], "Totals do not match")

    def test_export_is_csv_and_escapes_formula_like_text(self):
        dashboard = {
            "period": "30",
            "invoices": [{
                "invoice_number": "=1+1",
                "vendor": "@example",
                "invoice_date": "2026-11-28",
                "total": 50,
                "status": "Review",
                "failures": [{"name": "Totals do not match"}],
            }],
        }
        with patch("app._report_period_data", return_value=dashboard):
            response = self.client.get("/reports/export?period=30")

        self.assertEqual(response.mimetype, "text/csv")
        self.assertIn("filename=\"invoice-report-30-days.csv\"", response.headers["Content-Disposition"])
        self.assertIn("'=1+1,'@example", response.get_data(as_text=True))

    def test_period_form_preserves_active_tab(self):
        with patch("app.q", return_value=[]):
            response = self.client.get("/reports?tab=history")
        body = response.get_data(as_text=True)
        self.assertEqual(response.status_code, 200)
        self.assertIn('<input type="hidden" name="tab" value="history" data-sync-tab>', body)
        self.assertIn('class="tp on" id="historyPane"', body)


if __name__ == "__main__":
    unittest.main()
