BILL_TYPES = (
    "Invoice",
    "Receipt",
    "Purchase Order",
    "Electricity Bill",
    "Water Bill",
    "Utility Bill",
    "Restaurant Bill",
    "Hotel Bill",
    "Medical Bill",
    "Telecom Bill",
    "Transport Bill",
    "Retail Bill",
    "Service Invoice",
    "GST Tax Invoice",
    "Supplier Invoice",
    "International Invoice",
    "Freelance Invoice",
    "Construction Bill",
    "E-commerce Invoice",
    "Other",
)

KEYS = {
    "Restaurant Bill": ["restaurant", "table no", "food bill", "dine in", "dining", "tip"],
    "Hotel Bill": ["hotel bill", "room rate", "check-in", "check-out", "lodging", "guest folio"],
    "Medical Bill": ["pharmacy", "prescription", "medicine", "drug invoice", "patient bill", "medical bill"],
    "Telecom Bill": ["telephone bill", "internet bill", "broadband", "mobile plan", "data usage", "phone bill"],
    "Transport Bill": ["shipping label", "freight", "ride fare", "transport bill", "waybill", "delivery invoice"],
    "Retail Bill": ["retail receipt", "cashier", "change due", "items purchased", "shop bill"],
    "Service Invoice": ["consulting services", "professional services", "service invoice"],
    "Freelance Invoice": ["freelance invoice", "freelancer", "consultant invoice", "hours billed"],
    "Construction Bill": ["construction material", "building materials", "cement bill", "rebar", "construction bill"],
    "E-commerce Invoice": ["e-commerce invoice", "ecommerce invoice", "marketplace order", "online order invoice"],
    "International Invoice": ["international invoice", "commercial invoice", "export invoice", "import invoice"],
    "Supplier Invoice": ["supplier invoice", "vendor invoice", "purchase invoice"],
    "Electricity Bill": ["electricity bill", "power bill", "units consumed", "kwh"],
    "Water Bill": ["water bill", "water usage", "sewage bill"],
    "Utility Bill": ["utility bill", "meter reading"],
    "GST Tax Invoice": ["gst tax invoice", "gstin", "cgst", "sgst", "igst"],
    "Invoice": ["invoice", "bill to", "subtotal", "gst", "invoice no", "amount due"],
    "Receipt": ["receipt", "thank you", "paid", "cashier", "change due"],
    "Agreement": ["agreement", "hereby", "parties", "witness", "governing law", "termination"],
    "Purchase Order": ["purchase order", "po number", "ship to", "delivery date"],
    "Policy": ["policy", "terms and conditions", "terms & conditions", "privacy"],
}

def classify(text):
    t = (text or "").lower()
    scores = {k: sum(t.count(w) for w in ws) for k, ws in KEYS.items()}
    if "restaurant receipt" in t or "restaurant bill" in t:
        return "Restaurant Bill"
    specific_types = [
        key for key in BILL_TYPES
        if key not in ("Invoice", "Receipt", "Purchase Order", "Other")
    ]
    bill_scores = {key: scores[key] for key in specific_types}
    best_bill = max(bill_scores, key=bill_scores.get)
    if bill_scores[best_bill] > 0:
        return best_bill
    bill_scores = {key: scores[key] for key in ("Invoice", "Receipt", "Purchase Order")}
    best_bill = max(bill_scores, key=bill_scores.get)
    if bill_scores[best_bill] > 0:
        return best_bill
    best = max(scores, key=scores.get)
    return best if scores[best] > 0 else "Other"
