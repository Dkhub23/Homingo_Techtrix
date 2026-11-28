import unittest

from services import escalation_service, invoice_validator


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


if __name__ == "__main__":
    unittest.main()
