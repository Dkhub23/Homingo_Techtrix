"""Decimal-based invoice calculations and conservative reconciliation checks."""

import re
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP

import config
from services.money import parse_decimal

CENT = Decimal("0.01")
DEFAULT_TOLERANCE = Decimal(config.DEFAULT_INVOICE_ROUNDING_TOLERANCE)
MAX_TOLERANCE = Decimal(config.MAX_INVOICE_ROUNDING_TOLERANCE)
NAMED_TAXES = (
    "cgst", "sgst", "igst", "utgst", "vat", "sales_tax", "service_tax",
    "cess", "tds", "withholding_tax",
)


def _decimal(value, label, errors, required=False):
    if value in (None, ""):
        if required:
            errors.append(f"{label} is missing.")
        return None
    if isinstance(value, bool):
        errors.append(f"{label} must be a number.")
        return None
    number = parse_decimal(value)
    if number is None:
        errors.append(f"{label} must be a valid number.")
        return None
    return number


def _money(value):
    return value.quantize(CENT, rounding=ROUND_HALF_UP) if value is not None else None


def _json_number(value):
    return format(_money(value), ".2f") if value is not None else None


def _tax_components(invoice, errors, warnings, tolerance, subtotal, discount):
    components = []
    raw_components = invoice.get("tax_components")
    if isinstance(raw_components, dict):
        raw_components = [
            {"name": name, **(value if isinstance(value, dict) else {"amount": value})}
            for name, value in raw_components.items()
        ]
    if raw_components is not None and not isinstance(raw_components, list):
        errors.append("Tax components must be a list or object.")
        raw_components = []

    named_values = {}
    for raw in raw_components or []:
        if not isinstance(raw, dict):
            errors.append("Each tax component must be an object.")
            continue
        name = str(raw.get("name") or "Tax").strip() or "Tax"
        key = re.sub(r"[^a-z0-9]+", "_", name.lower()).strip("_")
        named_values[key] = raw
    for name in NAMED_TAXES:
        rate = invoice.get(f"{name}_rate")
        amount = invoice.get(f"{name}_amount")
        if (rate not in (None, "") or amount not in (None, "")) and name not in named_values:
            named_values[name] = {"name": name.upper(), "rate": rate, "amount": amount}
    components = list(named_values.values())
    results = []
    calculated_total = Decimal("0")
    complete = True
    has_tax_information = bool(components)
    tax_inclusive = invoice.get("tax_inclusive")
    discount_timing = invoice.get("discount_timing")
    for index, component in enumerate(components, 1):
        label = str(component.get("name") or f"Tax {index}")
        rate = _decimal(component.get("rate"), f"{label} rate", errors)
        amount = _decimal(component.get("amount"), f"{label} amount", errors)
        base = _decimal(component.get("taxable_base"), f"{label} taxable base", errors)
        if base is None:
            if tax_inclusive is True and rate not in (None, Decimal("0")) and amount is not None:
                base = amount * Decimal("100") / rate
            elif subtotal is not None:
                base = subtotal - (discount if discount_timing != "after_tax" else Decimal("0"))
        if rate is None and amount is not None and base not in (None, Decimal("0")):
            rate = amount * Decimal("100") / base
        calculated_amount = (
            _money(base * rate / Decimal("100"))
            if base is not None and rate is not None else amount
        )
        if calculated_amount is None:
            complete = False
            warnings.append(f"{label}: tax amount cannot be inferred because its rate, amount, or taxable base is missing.")
        if rate is not None and base is None:
            complete = False
            warnings.append(f"{label}: taxable base is missing and cannot be inferred.")
        if rate is not None and rate < 0:
            errors.append(f"{label} rate cannot be negative.")
        if base is not None and base < 0:
            errors.append(f"{label} taxable base cannot be negative.")
        if amount is not None and rate is not None and base is not None and rate >= 0 and base >= 0:
            if abs(_money(calculated_amount) - _money(amount)) > tolerance:
                errors.append(
                    f"{label} mismatch: calculated {_json_number(calculated_amount)} from "
                    f"{_json_number(base)} at {_json_number(rate)}%, but the invoice shows {_json_number(amount)}."
                )
        if calculated_amount is not None:
            calculated_total += calculated_amount
        else:
            complete = False
        results.append({
            "name": label,
            "rate": _json_number(rate),
            "extracted_amount": _json_number(amount),
            "calculated_amount": _json_number(calculated_amount),
            "taxable_base": _json_number(base),
        })

    stated_tax_value = invoice.get("total_tax")
    if stated_tax_value in (None, ""):
        stated_tax_value = invoice.get("tax")
    stated_tax = _decimal(stated_tax_value, "Total tax", errors)
    has_tax_information = has_tax_information or (stated_tax is not None and stated_tax != 0)
    if not components:
        if stated_tax in (None, Decimal("0")):
            calculated_total = Decimal("0")
        else:
            warnings.append("Tax breakdown is missing; the stated tax total cannot be checked by component.")
            calculated_total = stated_tax
    elif stated_tax is None:
        if complete:
            stated_tax = _money(calculated_total)
    elif complete and abs(_money(calculated_total) - _money(stated_tax)) > tolerance:
        errors.append(
            f"Total tax mismatch: extracted {_json_number(stated_tax)}, "
            f"but the tax components total {_json_number(calculated_total)}."
        )

    return _money(calculated_total), stated_tax, results, has_tax_information


def validate_invoice(invoice, tolerance=None):
    """Return original extracted values and independently calculated totals."""
    if not isinstance(invoice, dict):
        raise ValueError("Invoice data must be an object.")

    errors = []
    warnings = []
    try:
        configured_tolerance = Decimal(
            str(DEFAULT_TOLERANCE if tolerance is None else tolerance)
        )
    except InvalidOperation as error:
        raise ValueError("Invoice rounding tolerance must be a valid number.") from error
    if not configured_tolerance.is_finite() or configured_tolerance < 0:
        raise ValueError("Invoice rounding tolerance must be a finite non-negative number.")
    if configured_tolerance > MAX_TOLERANCE:
        raise ValueError(f"Invoice rounding tolerance cannot exceed {_json_number(MAX_TOLERANCE)}.")

    items = invoice.get("line_items")
    if items is None:
        items = []
    elif not isinstance(items, list):
        errors.append("Line items must be a list.")
        items = []
    calculated_items = []
    line_amounts = []
    all_items_complete = bool(items)
    for index, item in enumerate(items, 1):
        label = f"Line item {index}"
        if not isinstance(item, dict):
            errors.append(f"{label} must be an object.")
            all_items_complete = False
            continue
        quantity = _decimal(item.get("quantity"), f"{label} quantity", errors)
        rate = _decimal(item.get("rate"), f"{label} rate", errors)
        extracted_amount = _decimal(item.get("amount"), f"{label} amount", errors)
        line_discount = _decimal(item.get("discount_amount"), f"{label} discount", errors) or Decimal("0")
        line_charge = _decimal(item.get("additional_charge"), f"{label} charge", errors) or Decimal("0")
        amount = None
        is_adjustment = bool(re.search(
            r"\b(?:round(?:ing)?|discount|rebate|allowance)\b",
            str(item.get("description") or ""),
            re.I,
        ))
        if quantity is not None and quantity <= 0:
            errors.append(f"{label} quantity must be greater than zero.")
        if rate is not None and rate < 0 and not is_adjustment:
            errors.append(f"{label} rate cannot be negative.")
        if quantity is not None and rate is not None and quantity > 0:
            amount = _money(quantity * rate - line_discount + line_charge)
            if extracted_amount is not None and abs(amount - _money(extracted_amount)) > configured_tolerance:
                errors.append(
                    f"{label} amount mismatch: quantity × rate, discount, and charges equal {_json_number(amount)}, "
                    f"but the invoice shows {_json_number(extracted_amount)}."
                )
        elif extracted_amount is not None:
            amount = _money(extracted_amount)
        else:
            all_items_complete = False
            warnings.append(f"{label}: amount is missing and cannot be calculated from quantity and rate.")
        if amount is not None:
            line_amounts.append(amount)
        calculated_items.append({
            "description": str(item.get("description") or ""),
            "extracted_amount": _json_number(extracted_amount),
            "calculated_amount": _json_number(amount),
        })

    extracted_subtotal = _decimal(invoice.get("subtotal"), "Subtotal", errors)
    calculated_subtotal = None
    if items and all_items_complete and len(line_amounts) == len(items):
        line_sum = _money(sum(line_amounts, Decimal("0")))
        calculated_subtotal = line_sum
        if extracted_subtotal is not None and abs(calculated_subtotal - _money(extracted_subtotal)) > configured_tolerance:
            errors.append(
                f"Subtotal mismatch: extracted {_json_number(extracted_subtotal)}, "
                f"but calculated {_json_number(calculated_subtotal)}."
            )
    elif extracted_subtotal is not None:
        calculated_subtotal = _money(extracted_subtotal)
    elif not items:
        warnings.append("No line items were extracted; unable to independently calculate the subtotal.")
    else:
        warnings.append("Subtotal cannot be calculated because a line amount is missing.")

    discount = _decimal(
        invoice.get("discount_amount", invoice.get("discount")),
        "Discount",
        errors,
    )
    discount = discount or Decimal("0")
    subtotal_for_tax = extracted_subtotal if extracted_subtotal is not None else calculated_subtotal
    calculated_tax, extracted_tax, tax_results, has_tax_information = _tax_components(
        invoice, errors, warnings, configured_tolerance, subtotal_for_tax, discount
    )
    charges_value = invoice.get("additional_charges")
    charges_complete = True
    if isinstance(charges_value, list):
        charges = Decimal("0")
        for index, charge in enumerate(charges_value, 1):
            if not isinstance(charge, dict):
                errors.append(f"Additional charge {index} must be an object.")
                charges_complete = False
                continue
            amount = _decimal(charge.get("amount"), f"Additional charge {index}", errors)
            if amount is not None:
                is_rounding = bool(re.search(r"\bround(?:ing)?\b", str(charge.get("name") or ""), re.I))
                if amount < 0 and not is_rounding:
                    errors.append(f"Additional charge {index} cannot be negative.")
                charges += amount
            else:
                warnings.append(f"Additional charge {index} has no amount; unable to calculate the invoice total.")
                charges_complete = False
    else:
        charges = _decimal(charges_value, "Additional charges", errors)
    charges = charges or Decimal("0")
    if discount < 0:
        errors.append("Discount cannot be negative.")
    has_rounding_adjustment = isinstance(charges_value, list) and any(
        isinstance(charge, dict)
        and re.search(r"\bround(?:ing)?\b", str(charge.get("name") or ""), re.I)
        for charge in charges_value
    )
    if charges < 0 and not has_rounding_adjustment:
        errors.append("Additional charges cannot be negative.")

    extracted_total = _decimal(invoice.get("total"), "Invoice total", errors)
    tax_inclusive_value = invoice.get("tax_inclusive")
    if tax_inclusive_value not in (None, True, False):
        errors.append("Tax-inclusive status must be true, false, or unknown.")
        tax_inclusive_value = None
    tax_inclusive = tax_inclusive_value
    tax_inclusive_inferred = False
    calculated_total = None
    if calculated_subtotal is not None and calculated_tax is not None and charges_complete:
        if calculated_tax and tax_inclusive_value is None and extracted_total is not None:
            exclusive_total = _money(calculated_subtotal - discount + charges + calculated_tax)
            inclusive_total = _money(calculated_subtotal - discount + charges)
            if extracted_total is not None and abs(exclusive_total - _money(extracted_total)) <= configured_tolerance:
                calculated_total = exclusive_total
                tax_inclusive = False
                tax_inclusive_inferred = True
            elif extracted_total is not None and abs(inclusive_total - _money(extracted_total)) <= configured_tolerance:
                calculated_total = inclusive_total
                tax_inclusive = True
                tax_inclusive_inferred = True
            else:
                calculated_total = exclusive_total
                difference = min(
                    abs(_money(extracted_total) - exclusive_total),
                    abs(_money(extracted_total) - inclusive_total),
                )
                errors.append(
                    f"Invoice total mismatch: neither tax-exclusive total {_json_number(exclusive_total)} "
                    f"nor tax-inclusive total {_json_number(inclusive_total)} matches "
                    f"{_json_number(extracted_total)}; closest difference is {_json_number(difference)}."
                )
                warnings.append(
                    f"Tax inclusion could not be inferred because the total differs from both candidate totals by at least {_json_number(difference)}."
                )
        else:
            if tax_inclusive_value is None and calculated_tax:
                calculated_total = _money(calculated_subtotal - discount + charges + calculated_tax)
            else:
                tax_to_add = Decimal("0") if tax_inclusive_value is True else calculated_tax
                calculated_total = _money(calculated_subtotal - discount + charges + tax_to_add)
            if extracted_total is not None and abs(calculated_total - _money(extracted_total)) > configured_tolerance:
                difference = abs(calculated_total - _money(extracted_total))
                errors.append(
                    f"Invoice total mismatch: extracted {_json_number(extracted_total)}, "
                    f"but calculated {_json_number(calculated_total)} (difference {_json_number(difference)})."
                )

    paid_amount = _decimal(invoice.get("paid_amount"), "Paid amount", errors)
    extracted_balance = _decimal(invoice.get("balance_due"), "Balance due", errors)
    calculated_balance = None
    if paid_amount is not None and paid_amount < 0:
        errors.append("Paid amount cannot be negative.")
    if extracted_balance is not None and extracted_balance < 0:
        errors.append("Balance due cannot be negative.")
    if extracted_total is not None and (paid_amount is not None or extracted_balance is not None):
        if paid_amount is not None and extracted_balance is not None:
            calculated_balance = _money(extracted_total - paid_amount)
            if abs(_money(paid_amount + extracted_balance - extracted_total)) > configured_tolerance:
                errors.append("Paid amount and balance due do not reconcile with the invoice total.")
        elif paid_amount is not None:
            calculated_balance = _money(extracted_total - paid_amount)
        else:
            calculated_balance = _money(extracted_balance)

    exchange_rate = _decimal(invoice.get("exchange_rate"), "Exchange rate", errors)
    converted_total = _decimal(invoice.get("converted_total"), "Converted total", errors)
    conversion_result = None
    conversion_currency = invoice.get("conversion_currency")
    if converted_total is not None and exchange_rate is None:
        warnings.append("Converted total is present without an exchange rate; unable to verify the conversion.")
    if exchange_rate is not None:
        if exchange_rate <= 0:
            errors.append("Exchange rate must be greater than zero.")
        elif not invoice.get("currency") or not conversion_currency:
            warnings.append("Currency conversion is missing a source or target currency.")
        elif extracted_total is None:
            warnings.append("Invoice total is missing; unable to calculate the converted total.")
        else:
            calculated_converted_total = _money(extracted_total * exchange_rate)
            if converted_total is not None and abs(
                calculated_converted_total - _money(converted_total)
            ) > configured_tolerance:
                errors.append(
                    f"Converted total mismatch: extracted {_json_number(converted_total)} "
                    f"{conversion_currency}, but calculated {_json_number(calculated_converted_total)} "
                    f"{conversion_currency} using the stated exchange rate."
                )
            conversion_result = {
                "rate": _json_number(exchange_rate),
                "source_currency": invoice.get("currency"),
                "target_currency": conversion_currency,
                "extracted_total": _json_number(converted_total),
                "calculated_total": _json_number(calculated_converted_total),
            }

    return {
        "is_valid": not errors and not warnings,
        "status": "invalid" if errors else "warning" if warnings else "valid",
        "validation_errors": errors,
        "validation_warnings": list(dict.fromkeys(warnings)),
        "calculated_subtotal": _json_number(calculated_subtotal),
        "calculated_tax": _json_number(calculated_tax),
        "calculated_total": _json_number(calculated_total),
        "calculated_balance_due": _json_number(calculated_balance),
        "extracted_subtotal": _json_number(extracted_subtotal),
        "extracted_tax": _json_number(extracted_tax),
        "extracted_total": _json_number(extracted_total),
        "extracted_paid_amount": _json_number(paid_amount),
        "extracted_balance_due": _json_number(extracted_balance),
        "currency": invoice.get("currency"),
        "tax_inclusive": tax_inclusive,
        "tax_inclusive_inferred": tax_inclusive_inferred,
        "tax_components": tax_results,
        "calculated_line_items": calculated_items,
        "has_tax_information": has_tax_information,
        "currency_conversion": conversion_result,
    }
