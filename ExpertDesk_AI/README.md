# ExpertDesk AI – AI-powered Business Work Assistant (C1)

Flask + SQLite + vanilla HTML/CSS/JS + Gemini API. Invoice Intelligence is the hero feature:
**extract (Gemini) → verify (Python rules) → human review → PDF report → history.**

## Run
```bash
python -m venv venv && source venv/bin/activate      # Windows: venv\Scripts\activate
pip install -r requirements.txt
cp .env.example .env                                  # add GEMINI_API_KEY (optional – see below)
python app.py                                         # open http://127.0.0.1:5000
```
Without a Gemini key the app still works in fallback mode (regex extraction + Python validation); AI chat,
summaries and explanations need the key. OCR for scans/images needs the Tesseract binary installed.

## Main pages
- **Home** introduces ExpertDesk AI and provides one entry point to the app.
- **Dashboard** shows review counts, verification activity, alerts and quick actions.
- **Check Invoice** accepts a new upload, an existing file, or manual values.
- **Invoices** combines invoice filters with a Files tab and document previews.
- **Ask AI** combines business-data chat and document analysis.
- **Reports** combines downloads, activity history, handoff records, and data-backed insights.
- **Settings & Help** contains preferences, connection status, setup help, and limitations.

The invoice review screen shows editable fields and line items, verification checks, and the explanation together.
Saving re-runs the checks; approval is blocked while any check fails. Escalations are stored in the Reports handoff
history for later accountant handoff; the app does not send email.

## Demo (ABC Traders)
1. Open Check Invoice and upload `samples/Invoice_002_mismatch.pdf`.
2. Review the total mismatch (11,800 vs calculated 11,500), edit if needed, and save to re-run checks.
3. Generate an invoice PDF report or save an accountant handoff package.

## Test invoices
Run `python samples/make_sample.py` to generate 12 PDF fixtures and add them to SQLite. The fixtures cover valid invoices,
approved and rejected decisions, total mismatches, line-item mismatches, duplicate numbers, missing fields,
invalid due dates, zero-tax invoices and unusually high tax rates.

## Layout
`app.py` routes · `services/` extraction, classifier, Gemini, validator, reports · `database/` SQLite · `templates/` + `static/` UI
