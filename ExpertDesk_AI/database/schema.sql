CREATE TABLE IF NOT EXISTS documents(id INTEGER PRIMARY KEY, filename TEXT, stored_name TEXT, ext TEXT, doc_type TEXT, status TEXT, pages INTEGER, text TEXT, uploaded_at TEXT);
CREATE TABLE IF NOT EXISTS invoices(id INTEGER PRIMARY KEY, document_id INTEGER, invoice_number TEXT, vendor TEXT, invoice_date TEXT, due_date TEXT, subtotal REAL, tax REAL, total REAL, line_items TEXT, status TEXT, decision TEXT DEFAULT 'pending', checks TEXT, explanation TEXT, source TEXT, created_at TEXT, verified_at TEXT);
CREATE TABLE IF NOT EXISTS expenses(id INTEGER PRIMARY KEY, document_id INTEGER, merchant TEXT, date TEXT, amount REAL, category TEXT, payment_method TEXT, created_at TEXT);
CREATE TABLE IF NOT EXISTS ai_tasks(id INTEGER PRIMARY KEY, task_type TEXT, title TEXT, document_id INTEGER, ref_id INTEGER, status TEXT, result TEXT, created_at TEXT);
CREATE TABLE IF NOT EXISTS messages(id INTEGER PRIMARY KEY, role TEXT, content TEXT, created_at TEXT, session_id INTEGER);
CREATE TABLE IF NOT EXISTS chat_sessions(id INTEGER PRIMARY KEY, title TEXT NOT NULL DEFAULT 'New chat', created_at TEXT, updated_at TEXT);
CREATE TABLE IF NOT EXISTS reports(id INTEGER PRIMARY KEY, title TEXT, kind TEXT, related_id INTEGER, file_path TEXT, summary TEXT, status TEXT, created_at TEXT);
CREATE TABLE IF NOT EXISTS settings(key TEXT PRIMARY KEY, value TEXT);
CREATE TABLE IF NOT EXISTS invoice_escalations(id INTEGER PRIMARY KEY, invoice_id INTEGER NOT NULL, document_id INTEGER, package_json TEXT NOT NULL, status TEXT DEFAULT 'Pending handoff', created_at TEXT);
