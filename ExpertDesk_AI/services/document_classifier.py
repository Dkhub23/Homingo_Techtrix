KEYS = {
    "Invoice": ["invoice", "bill to", "subtotal", "gst", "invoice no", "amount due"],
    "Receipt": ["receipt", "thank you", "paid", "cashier", "change due"],
    "Agreement": ["agreement", "hereby", "parties", "witness", "governing law", "termination"],
    "Purchase Order": ["purchase order", "po number", "ship to", "delivery date"],
    "Policy": ["policy", "terms and conditions", "terms & conditions", "privacy"],
}

def classify(text):
    t = (text or "").lower()
    scores = {k: sum(t.count(w) for w in ws) for k, ws in KEYS.items()}
    best = max(scores, key=scores.get)
    return best if scores[best] > 0 else "Other"
