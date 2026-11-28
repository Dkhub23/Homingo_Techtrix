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
On first launch, create the initial business and Admin user. Existing local records stay in that first business.
Admins can add users, assign Admin/Editor/Viewer roles, create additional business workspaces, and switch between
businesses. Each business has a separate SQLite database and separate uploads/reports. Editors can modify records;
Viewers can read/export records and run document analysis without changing business records. User passwords are stored
as one-way hashes. Set a stable random `SECRET_KEY` in `.env`; set `SESSION_COOKIE_SECURE=true` when serving over HTTPS.
Generate a key with `python -c "import secrets; print(secrets.token_hex(32))"`.
Without a Gemini key the app still works in fallback mode (regex extraction + Python validation); AI chat,
summaries and explanations need the key. OCR for scans/images needs the Tesseract application installed.
On Windows, install Tesseract OCR and either add its install directory to `PATH` or set `TESSERACT_CMD`
in `.env` to the full path of `tesseract.exe`. Uploads that need OCR remain saved with a clear setup message;
use **Re-process text and page references** after installing OCR.

## Main pages
- **Home** introduces ExpertDesk AI and provides one entry point to the app.
- **Dashboard** shows review counts, verification activity, alerts and quick actions.
- **Check Invoice** accepts a new upload, an existing file, or manual values.
- **Invoices** combines invoice filters with a Files tab and document previews.
- **Ask AI** combines business-data chat and document analysis.
- **Specialist workflows** organize insurance claim information, tax-preparation documents, legal text, and technical support evidence. They provide informational summaries and checklists, not professional decisions.
- **Accounting CSV** imports validated invoice/expense data and exports business-scoped CSV files. These are generic CSV exchanges, not live QuickBooks/Xero connections.
- **Reports** combines downloads, activity history, handoff records, and data-backed insights.
- **Team & Businesses** lets Admins manage members and isolated business workspaces.
- **Settings & Help** contains preferences, connection status, setup help, and limitations.

The invoice review screen shows editable fields and line items, verification checks, and the explanation together.
Saving re-runs the checks; approval is blocked while any check fails. Escalations are stored in the Reports handoff
history for later accountant handoff; the app does not send email.

Specialist workflows require a configured Gemini API key. Uploaded files and application records are stored locally;
when Gemini is enabled, selected document text is sent to Google Gemini to generate AI results. Accounting CSV
imports are validated before saving and invoice imports are placed in the human-review queue. Back up the team
registry (`database/team_auth.sqlite3`), business databases, and the matching upload/report directories together.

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
