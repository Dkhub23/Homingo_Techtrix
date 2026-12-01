import unittest

from services.invoice_calculator import validate_invoice


def bill(kind, currency, subtotal, tax, total, components=None, **extra):
    return {
        "document_type": kind,
        "currency": currency,
        "subtotal": subtotal,
        "tax": tax,
        "total_tax": tax,
        "total": total,
        "tax_components": components if components is not None else [{"name": "No tax", "amount": 0}],
        "tax_inclusive": False,
        "line_items": [{"description": kind, "quantity": 1, "rate": subtotal, "amount": subtotal}],
        "discount_amount": 0,
        "additional_charges": [],
        **extra,
    }


UNIVERSAL_BILLS = [
    bill("GST invoice", "INR", 27000, 4860, 31860, [
        {"name": "CGST", "rate": 9, "amount": 2430, "taxable_base": 27000},
        {"name": "SGST", "rate": 9, "amount": 2430, "taxable_base": 27000},
    ], line_items=[
        {"description": "Design", "quantity": 1, "rate": 15000, "amount": 15000},
        {"description": "Testing", "quantity": 10, "rate": 800, "amount": 8000},
        {"description": "Hosting", "quantity": 1, "rate": 4000, "amount": 4000},
    ]),
    bill("IGST invoice", "INR", 100, 18, 118, [
        {"name": "IGST", "rate": 18, "amount": 18, "taxable_base": 100},
    ]),
    bill("VAT service invoice", "EUR", 100, 20, 120, [
        {"name": "VAT", "rate": 20, "amount": 20, "taxable_base": 100},
    ]),
    bill("Retail sales tax", "USD", 100, 7, 107, [
        {"name": "Sales tax", "rate": 7, "amount": 7, "taxable_base": 100},
    ]),
    bill("Retail no-tax receipt", "USD", 100, 0, 100),
    bill("Restaurant bill", "INR", 100, 5, 115, [
        {"name": "Restaurant tax", "rate": 5, "amount": 5, "taxable_base": 100},
    ], additional_charges=[{"name": "Tip", "amount": 10}]),
    bill("Hotel bill", "EUR", 400, 40, 460, [
        {"name": "VAT", "rate": 10, "amount": 40, "taxable_base": 400},
    ], additional_charges=[{"name": "Service fee", "amount": 20}]),
    bill("Electricity bill", "INR", 200, 0, 200),
    bill("Water bill", "INR", 75, 0, 75),
    bill("Telecom bill", "USD", 120, 12, 132, [
        {"name": "Service tax", "rate": 10, "amount": 12, "taxable_base": 120},
    ]),
    bill("Pharmacy receipt", "INR", 50, 2.5, 52.5, [
        {"name": "VAT", "rate": 5, "amount": 2.5, "taxable_base": 50},
    ]),
    bill("Delivery bill", "GBP", 80, 8, 93, [
        {"name": "VAT", "rate": 10, "amount": 8, "taxable_base": 80},
    ], additional_charges=[{"name": "Delivery", "amount": 5}]),
    bill("Purchase order", "USD", 250, 0, 250),
    bill("E-commerce invoice", "EUR", 100, 9, 99, [
        {"name": "VAT", "rate": 10, "amount": 9, "taxable_base": 90},
    ], discount_amount=10, discount_timing="before_tax"),
    bill("Tax-inclusive invoice", "EUR", 118, 18, 118, [
        {"name": "VAT", "rate": 18, "amount": 18, "taxable_base": 100},
    ], tax_inclusive=True),
    bill("Part-paid invoice", "USD", 100, 20, 120, [
        {"name": "VAT", "rate": 20, "amount": 20, "taxable_base": 100},
    ], paid_amount=50, balance_due=70),
]


class InvoiceCalculatorTests(unittest.TestCase):
    def test_varied_billing_structures_reconcile(self):
        self.assertGreaterEqual(len(UNIVERSAL_BILLS), 15)
        for invoice in UNIVERSAL_BILLS:
            with self.subTest(invoice=invoice["document_type"]):
                result = validate_invoice(invoice)
                self.assertEqual(result["validation_errors"], [])
                self.assertEqual(result["status"], "valid")
                self.assertEqual(result["calculated_total"], f"{invoice['total']:.2f}")

    def test_user_sample_calculates_with_decimal_values(self):
        result = validate_invoice(UNIVERSAL_BILLS[0])

        self.assertEqual(result["calculated_subtotal"], "27000.00")
        self.assertEqual(result["calculated_tax"], "4860.00")
        self.assertEqual(result["calculated_total"], "31860.00")
        self.assertTrue(result["is_valid"])

    def test_gst_components_use_matching_subtotal_as_shared_tax_base(self):
        invoice = bill("GST invoice", "INR", 2350, 423, 2773, [
            {"name": "CGST", "rate": 9, "amount": "211.50"},
            {"name": "SGST", "rate": 9, "amount": "211.50"},
        ], tax_inclusive=None, line_items=[
            {"description": "Taxable goods", "quantity": 1, "rate": 2350, "amount": 2350},
        ])

        result = validate_invoice(invoice)

        self.assertEqual(result["status"], "valid")
        self.assertEqual(result["calculated_tax"], "423.00")
        self.assertEqual(result["calculated_total"], "2773.00")
        self.assertEqual(
            [component["calculated_amount"] for component in result["tax_components"]],
            ["211.50", "211.50"],
        )
        self.assertEqual(
            [component["taxable_base"] for component in result["tax_components"]],
            ["2350.00", "2350.00"],
        )

    def test_explicit_taxable_base_overrides_subtotal(self):
        invoice = bill("Mixed taxable and exempt goods", "INR", 1500, 90, 1590, [
            {"name": "CGST", "rate": 9, "amount": 45, "taxable_base": 500},
            {"name": "SGST", "rate": 9, "amount": 45, "taxable_base": 500},
        ], tax_inclusive=False, line_items=[
            {"description": "Mixed goods", "quantity": 1, "rate": 1500, "amount": 1500},
        ])

        result = validate_invoice(invoice)

        self.assertEqual(result["calculated_tax"], "90.00")
        self.assertEqual([item["taxable_base"] for item in result["tax_components"]], ["500.00", "500.00"])
        self.assertEqual(result["status"], "valid")

    def test_tax_base_defaults_to_subtotal_for_inclusive_and_differently_rated_taxes(self):
        inclusive = bill("Tax-inclusive invoice", "INR", 118, 18, 118, [
            {"name": "VAT", "rate": 18, "amount": 18},
        ], tax_inclusive=True)
        inclusive_result = validate_invoice(inclusive)
        self.assertEqual(inclusive_result["calculated_tax"], "18.00")
        self.assertEqual(inclusive_result["calculated_total"], "118.00")
        self.assertEqual(inclusive_result["status"], "valid")

        mixed_rates = bill("Mixed-rate invoice", "INR", 100, 23, 123, [
            {"name": "Reduced VAT", "rate": 5, "amount": 5},
            {"name": "Standard VAT", "rate": 18, "amount": 18},
        ], tax_inclusive=False)
        mixed_result = validate_invoice(mixed_rates)
        self.assertEqual(mixed_result["calculated_tax"], "23.00")
        self.assertEqual(mixed_result["calculated_total"], "123.00")
        self.assertEqual(mixed_result["status"], "valid")

    def test_before_tax_discount_reduces_the_inferred_tax_base(self):
        invoice = bill("Discounted GST invoice", "INR", 100, 9, 99, [
            {"name": "VAT", "rate": 10, "amount": 9},
        ], tax_inclusive=False, discount_amount=10, discount_timing="before_tax")

        result = validate_invoice(invoice)

        self.assertEqual(result["calculated_tax"], "9.00")
        self.assertEqual(result["calculated_total"], "99.00")
        self.assertEqual(result["status"], "valid")

    def test_subtotal_line_amount_tax_and_total_mismatches_are_reported(self):
        cases = []
        subtotal = bill("Subtotal mismatch", "INR", 99, 0, 99)
        subtotal["line_items"][0]["amount"] = 100
        subtotal["line_items"][0]["rate"] = 100
        cases.append((subtotal, "Subtotal mismatch"))

        line_amount = bill("Line mismatch", "INR", 100, 0, 100)
        line_amount["line_items"][0]["amount"] = 99
        cases.append((line_amount, "Line item 1 amount mismatch"))

        tax = bill("Tax mismatch", "INR", 100, 10, 110, [
            {"name": "VAT", "rate": 10, "amount": 8, "taxable_base": 100},
        ])
        cases.append((tax, "VAT mismatch"))

        total = bill("Total mismatch", "INR", 100, 0, 105)
        cases.append((total, "Invoice total mismatch"))

        for invoice, expected in cases:
            with self.subTest(expected=expected):
                result = validate_invoice(invoice)
                self.assertFalse(result["is_valid"])
                self.assertTrue(any(expected in error for error in result["validation_errors"]))

    def test_absent_tax_is_ignored_but_unreconciled_tax_mode_fails(self):
        missing_tax = {
            "subtotal": 100,
            "total": 100,
            "line_items": [{"quantity": 1, "rate": 100, "amount": 100}],
            "tax_inclusive": False,
        }
        result = validate_invoice(missing_tax)
        self.assertEqual(result["status"], "valid")
        self.assertEqual(result["calculated_tax"], "0.00")
        self.assertEqual(result["validation_warnings"], [])

        unknown_inclusion = bill("Unknown tax treatment", "INR", 100, 10, 105, [
            {"name": "VAT", "amount": 10},
        ])
        unknown_inclusion["tax_inclusive"] = None
        result = validate_invoice(unknown_inclusion)
        self.assertEqual(result["calculated_total"], "110.00")
        self.assertEqual(result["calculated_tax"], "10.00")
        self.assertFalse(result["is_valid"])
        self.assertTrue(any("closest difference is 5.00" in error for error in result["validation_errors"]))
        self.assertTrue(any("differs from both candidate totals" in warning for warning in result["validation_warnings"]))

    def test_tax_amount_without_rate_is_not_reported_as_calculated(self):
        invoice = bill("Unmarked tax treatment", "INR", 100, 10, 110, [
            {"name": "VAT", "amount": 10},
        ])
        invoice["tax_inclusive"] = None

        result = validate_invoice(invoice)

        self.assertEqual(result["calculated_total"], "110.00")
        self.assertEqual(result["calculated_tax"], "10.00")
        self.assertTrue(result["is_valid"])
        self.assertEqual(result["validation_warnings"], [])

    def test_currency_conversion_uses_only_the_stated_exchange_rate(self):
        invoice = bill("International invoice", "EUR", 100, 18, 118, [
            {"name": "VAT", "rate": 18, "amount": 18, "taxable_base": 100},
        ], exchange_rate="1.10", conversion_currency="USD", converted_total="129.80")

        result = validate_invoice(invoice)

        self.assertEqual(result["currency_conversion"]["calculated_total"], "129.80")
        self.assertEqual(result["currency_conversion"]["target_currency"], "USD")

        invoice["converted_total"] = "129.00"
        result = validate_invoice(invoice)
        self.assertTrue(any("Converted total mismatch" in error for error in result["validation_errors"]))

    def test_discounts_charges_and_rounding_tolerance(self):
        invoice = bill("Adjusted service invoice", "USD", 100, 9, 104, [
            {"name": "VAT", "rate": 10, "amount": 9, "taxable_base": 90},
        ], discount_amount=10, discount_timing="before_tax",
            additional_charges=[{"name": "Shipping", "amount": 5}])
        self.assertEqual(validate_invoice(invoice)["calculated_total"], "104.00")

        rounded = bill("Rounded items", "USD", 1, 0, 1)
        rounded["line_items"] = [{"quantity": 3, "rate": "0.333", "amount": "1.00"}]
        result = validate_invoice(rounded)
        self.assertEqual(result["calculated_subtotal"], "1.00")
        self.assertEqual(result["validation_errors"], [])

        rounded["line_items"][0]["amount"] = "1.04"
        rounded["subtotal"] = "1.04"
        rounded["total"] = "1.04"
        self.assertTrue(validate_invoice(rounded, tolerance="0.05")["is_valid"])
        self.assertFalse(validate_invoice(rounded)["is_valid"])

    def test_invalid_quantity_and_negative_values_are_rejected(self):
        invoice = bill("Invalid quantities", "INR", 1, 0, 1)
        invoice["line_items"][0]["quantity"] = 0
        invoice["discount_amount"] = -1

        result = validate_invoice(invoice)

        self.assertTrue(any("quantity must be greater than zero" in error for error in result["validation_errors"]))
        self.assertIn("Discount cannot be negative.", result["validation_errors"])

        invoice["line_items"][0]["quantity"] = "unknown"
        result = validate_invoice(invoice)
        self.assertTrue(any("quantity must be a valid number" in error for error in result["validation_errors"]))


if __name__ == "__main__":
    unittest.main()
