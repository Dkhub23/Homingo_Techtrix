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

## Demo (ABC Traders)
1. Invoice Manager → Add Invoice → upload `samples/Invoice_002_mismatch.pdf`
2. See the mismatch (total 11,800 vs calculated 11,500) in the Verification tab
3. Fix/Approve → Generate PDF report → check History and Analytics

## Layout
`app.py` routes · `services/` extraction, classifier, Gemini, validator, reports · `database/` SQLite · `templates/` + `static/` UI
