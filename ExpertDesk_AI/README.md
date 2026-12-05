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
The app opens directly into its local workspace without a login or setup page. Anyone who can reach the app can read,
change, or delete its records, so keep it on a trusted local machine and do not expose it to untrusted networks.
Set a stable random `SECRET_KEY` in `.env` when running multiple app instances; if omitted, the app stores a generated
key in `instance/secret_key` so sessions remain valid across restarts on that installation.
Set `SESSION_COOKIE_SECURE=true` when serving over HTTPS.
Generate a key with `python -c "import secrets; print(secrets.token_hex(32))"`.
Without a Gemini key the app still works in fallback mode (regex extraction + Python validation); AI chat,
summaries and explanations need the key. Scanned images/PDFs use Tesseract OCR when available. Invoice checks
send PNG/JPEG images to Gemini Vision whenever `GEMINI_VISION_FALLBACK` is enabled, even if OCR returns text;
the original image is authoritative because OCR can be inaccurate. Scanned PDFs use Vision when OCR returns no
text. Sending the original file to Google requires a configured Gemini key. Set
`GEMINI_VISION_FALLBACK=false` to disable direct file transfer and require local OCR. On Windows, install
Tesseract OCR and either add its install directory to `PATH` or set `TESSERACT_CMD` in `.env` to the full path
of `tesseract.exe`. The app also checks standard Windows Tesseract install locations when it is not on
`PATH`. If Vision fails and no invoice fields can be extracted, the app shows the error instead of saving a
blank invoice. Use **Re-process text and page references** after fixing OCR availability.

## Main pages
- **Home** introduces ExpertDesk AI and provides one entry point to the app.
- **Dashboard** shows review counts, verification activity, alerts and quick actions.
- **Check Invoice** accepts a new upload, an existing file, or manual values.
- **Invoices** combines invoice filters with a Files tab and document previews.
- **Ask AI** combines business-data chat and document analysis, with safe Markdown answers,
  retryable chat requests, formatted PDF exports, and Python-calculated invoice totals grouped by
  decision and stored currency.
- **Specialist workflows** organize insurance claim information, tax-preparation documents, legal text, and technical support evidence. They provide informational summaries and checklists, not professional decisions.
- **Accounting CSV** imports validated invoice/expense data and exports business-scoped CSV files. These are generic CSV exchanges, not live QuickBooks/Xero connections.
- **Reports** combines downloads, activity history, handoff records, and data-backed insights.
- **Settings & Help** contains preferences, connection status, usage help, and limitations.

The invoice review screen shows editable fields and line items, verification checks, and the explanation together.
Saving re-runs the checks; approval is blocked while any check fails. Escalations are stored in the Reports handoff
history for later accountant handoff; the app does not send email.

Invoice calculations use Python `Decimal`, compare the extracted amount with the original separately, and show a
server-computed re-check as fields are edited. An applicable subtotal may supply the shared base for one tax or a
matching CGST/SGST pair; explicit component bases take precedence. Tax-inclusive totals, mixed tax rates, or
discounts/charges with unclear tax treatment require explicit bases or manual review. Set
`INVOICE_ROUNDING_TOLERANCE` (default `0.01`) in the server
environment to change the comparison tolerance. Supported uploads include PDF, images, DOCX, XLSX, CSV, and legacy
XLS. Legacy DOC requires Antiword on `PATH` or an `ANTIWORD_CMD` executable path. Format support does not guarantee
accurate OCR or extraction from every vendor layout—review the
original document, especially when the calculation panel reports incomplete information.

Specialist workflows require a configured Gemini API key. Uploaded files and application records are stored locally;
when Gemini is enabled, selected document text is sent to Google Gemini to generate AI results. Accounting CSV
imports are validated before saving and invoice imports are placed in the human-review queue. Back up the team
registry (`database/team_auth.sqlite3`), business databases, and the matching upload/report directories together.

## Layout
`app.py` routes · `services/` extraction, classifier, Gemini, validator, reports · `database/` SQLite · `templates/` + `static/` UI
