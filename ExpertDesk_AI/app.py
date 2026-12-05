import os, json, re, uuid, datetime as dt, csv, io, hmac, secrets
from decimal import Decimal, InvalidOperation
from collections import Counter
from flask import Flask, Response, render_template, request, redirect, url_for, flash, jsonify, send_file, abort, session, g, has_app_context
from werkzeug.utils import secure_filename
import config
from database import db
from database.db import q, ex, init_db, delete_chat_session as delete_chat_session_record
from services import pdf_processor, document_classifier, gemini_service as ai, invoice_validator as val, invoice_calculator, report_service as rep, escalation_service
from services.money import decimal_text, parse_decimal
from services.chat_formatting import render_markdown

app = Flask(__name__)
app.config.update(
    SECRET_KEY=config.SECRET_KEY,
    MAX_CONTENT_LENGTH=config.MAX_MB * 1024 * 1024,
    SESSION_COOKIE_HTTPONLY=True,
    SESSION_COOKIE_SAMESITE="Lax",
    SESSION_COOKIE_SECURE=config.SESSION_COOKIE_SECURE,
)
for d in (config.UPLOAD_DIR, config.REPORT_DIR):
    os.makedirs(d, exist_ok=True)
init_db()

DEFAULTS = dict(business_name="My Business", currency="₹", language="English", detail="simple", theme="light", date_format="%d %b %Y")
CATEGORIES = ["Travel", "Food", "Office supplies", "Transport", "Software", "Other"]
now = lambda: dt.datetime.now().strftime("%Y-%m-%d %H:%M")

def upload_dir():
    business = getattr(g, "active_business", {}) if has_app_context() else {}
    return business.get("upload_path", config.UPLOAD_DIR)

def report_dir():
    business = getattr(g, "active_business", {}) if has_app_context() else {}
    return business.get("report_path", config.REPORT_DIR)

def setting(k):
    r = q("select value from settings where key=?", (k,), one=True)
    return r["value"] if r else DEFAULTS[k]

@app.context_processor
def inject():
    csrf_token = session.setdefault("_csrf_token", secrets.token_urlsafe(32))
    user = getattr(g, "current_user", None)
    return dict(S={k: setting(k) for k in DEFAULTS}, today=dt.date.today().strftime("%d %b %Y"),
                ai_on=ai.available(), csrf_token=csrf_token, current_user=user,
                current_role=getattr(g, "current_role", None), businesses=[],
                invoice_doc_types=document_classifier.BILL_TYPES)

@app.before_request
def prepare_request_context():
    endpoint = request.endpoint
    if endpoint == "static":
        return None

    if request.method in ("POST", "PUT", "PATCH", "DELETE") and not app.testing:
        expected = session.get("_csrf_token", "")
        supplied = request.headers.get("X-CSRF-Token") or request.form.get("_csrf_token", "")
        if not expected or not supplied or not hmac.compare_digest(expected, supplied):
            if request.path.startswith("/api/"):
                return jsonify(error="Your session token expired. Refresh the page and try again."), 400
            abort(400, description="Your session token expired. Refresh the page and try again.")

    g.current_user = None
    g.current_role = None
    g.active_business = {}
    g.database_token = db.activate_database(config.DB_PATH)
    return None

@app.teardown_request
def release_active_database(error=None):
    token = getattr(g, "database_token", None)
    if token is not None:
        db.reset_database(token)

@app.template_filter("money")
def money(v):
    amount = parse_decimal(v)
    return "-" if amount is None else f"{setting('currency')}{amount:,.2f}"

@app.template_filter("bc")
def badge_class(s):
    return {"Verified": "ok", "Processed": "ok", "Completed": "ok", "approved": "ok", "Review": "warn", "Needs OCR": "warn", "pending": "warn",
            "Pending handoff": "warn", "Failed": "bad", "rejected": "bad"}.get(s, "")

@app.template_filter("fromjson")
def fromjson(s):
    try: return json.loads(s or "[]")
    except Exception: return []

@app.errorhandler(ai.GeminiError)
def handle_gemini_error(error):
    app.logger.warning("Gemini request failed: %s", error)
    message = str(error)
    if request.path.startswith("/api/"):
        return jsonify(error=message), 503
    flash(message)
    return redirect(request.referrer or url_for("dashboard"))

@app.route("/setup", methods=["GET", "POST"])
def setup():
    return redirect(url_for("dashboard"))

@app.route("/login", methods=["GET", "POST"])
def login():
    return redirect(url_for("dashboard"))

@app.post("/logout")
def logout():
    return redirect(url_for("dashboard"))

@app.route("/business/switch", methods=["GET", "POST"])
@app.route("/team", methods=["GET", "POST"])
def retired_team_pages():
    return redirect(url_for("dashboard"))

def log_task(kind, title, doc_id=None, ref=None, status="Completed", result=""):
    return ex("insert into ai_tasks(task_type,title,document_id,ref_id,status,result,created_at) values(?,?,?,?,?,?,?)",
              (kind, title, doc_id, ref, status, result, now()))

def process_upload(f):
    name = secure_filename(f.filename or "")
    ext = name.rsplit(".", 1)[-1].lower() if "." in name else ""
    if ext not in config.ALLOWED:
        raise ValueError(f"Unsupported file type: {name or 'unnamed'}")
    stored = f"{uuid.uuid4().hex}.{ext}"
    os.makedirs(upload_dir(), exist_ok=True)
    path = os.path.join(upload_dir(), stored)
    f.save(path)
    processing_error = None
    try:
        page_texts = pdf_processor.extract_pages(path, ext)
    except pdf_processor.OCRUnavailableError as error:
        page_texts = []
        page_count = error.page_count
        processing_error = str(error)
    except ValueError:
        if os.path.exists(path):
            os.remove(path)
        raise
    else:
        page_count = len(page_texts)
    text = "\n".join(page_texts).strip()
    status = "Processed" if text else "Needs OCR"
    doc_id = ex(
        "insert into documents(filename,stored_name,ext,doc_type,status,pages,text,uploaded_at,processing_error)"
        " values(?,?,?,?,?,?,?,?,?)",
        (name, stored, ext, document_classifier.classify(text), status, page_count, text, now(), processing_error),
    )
    for page_number, page_text in enumerate(page_texts, 1):
        ex(
            "insert into document_pages(document_id,page_number,text) values(?,?,?)",
            (doc_id, page_number, page_text),
        )
    return doc_id


def reprocess_document(doc):
    path = os.path.join(upload_dir(), doc["stored_name"])
    page_texts = pdf_processor.extract_pages(path, doc["ext"])
    text = "\n".join(page_texts).strip()
    status = "Processed" if text else "Needs OCR"
    ex(
        "update documents set text=?,pages=?,status=?,doc_type=?,processing_error=null where id=?",
        (text, len(page_texts), status, document_classifier.classify(text), doc["id"]),
    )
    ex("delete from document_pages where document_id=?", (doc["id"],))
    for page_number, page_text in enumerate(page_texts, 1):
        ex(
            "insert into document_pages(document_id,page_number,text) values(?,?,?)",
            (doc["id"], page_number, page_text),
        )
    return status

def save_invoice(doc_id, data, source="ai", inv_id=None):
    data = dict(data)
    if "total_tax" not in data:
        data["total_tax"] = data.get("tax")
    if "tax" not in data:
        data["tax"] = data.get("total_tax")
    if not isinstance(data.get("line_items"), list):
        data["line_items"] = []
    others = [r["invoice_number"] for r in q("select invoice_number from invoices where id!=?", (inv_id or -1,))]
    checks, status = val.validate(data, others)
    confidence = str(data.get("confidence") or ("manual" if source == "manual" else "unknown")).lower()
    confidence = next((level for level in ("high", "medium", "low", "manual") if confidence.startswith(level)), "unknown")
    field_sources = data.get("field_sources") if isinstance(data.get("field_sources"), dict) else {}
    if doc_id:
        page_numbers = {row["page_number"] for row in q(
            "select page_number from document_pages where document_id=?", (doc_id,)
        )}
        field_sources = {
            field: sorted({
                int(page_number) for page_number in page_numbers_raw
                if str(page_number).isdigit() and int(page_number) in page_numbers
            })
            for field, page_numbers_raw in field_sources.items()
            if isinstance(page_numbers_raw, list)
        }
    if confidence in ("low", "unknown"):
        checks.append(dict(name="Extraction confidence", status="warn",
                           message="Extraction confidence is low or unavailable. Compare every field with the original document."))
        status = "Review"
    if data.get("extraction_error"):
        checks.append(dict(name="Document extraction", status="warn", message=str(data["extraction_error"])))
        status = "Review"
    if source == "accounting_csv":
        expl = "Imported from an accounting CSV. Review the extracted values and verification checks before approval."
    else:
        expl = ai.explain_invoice(data, checks, setting("language"), setting("detail"))
    vals = (data.get("invoice_number"), data.get("vendor"), data.get("invoice_date"), data.get("due_date"),
            decimal_text(data.get("subtotal")), decimal_text(data.get("total_tax", data.get("tax"))),
            decimal_text(data.get("total")), json.dumps(data["line_items"], default=str), status,
            json.dumps(checks), expl)
    if inv_id:
        ex("update invoices set invoice_number=?,vendor=?,invoice_date=?,due_date=?,subtotal=?,tax=?,total=?,line_items=?,status=?,checks=?,explanation=?,verified_at=?,decision='pending',confidence=case when ?='unknown' then confidence else ? end,field_sources=case when ?='{}' then field_sources else ? end,invoice_data=? where id=?",
           vals + (now() if status == "Verified" else None, confidence, confidence,
                   json.dumps(field_sources), json.dumps(field_sources), json.dumps(data, default=str), inv_id))
        return inv_id
    new = ex("insert into invoices(invoice_number,vendor,invoice_date,due_date,subtotal,tax,total,line_items,status,checks,explanation,document_id,source,created_at,verified_at,confidence,field_sources,invoice_data) values(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
             vals + (doc_id, source, now(), now() if status == "Verified" else None, confidence,
                     json.dumps(field_sources), json.dumps(data, default=str)))
    log_task("Invoice", f"Invoice verification {data.get('invoice_number') or ''}".strip(), doc_id, new, "Completed" if status == "Verified" else "Review", expl)
    return new

def run_invoice(doc_id, inv_id=None):
    doc = q("select * from documents where id=?", (doc_id,), one=True)
    if not doc: abort(404)
    page_texts = [row["text"] for row in q(
        "select text from document_pages where document_id=? order by page_number", (doc_id,)
    )]
    text = doc["text"] or ""
    has_readable_text = bool(text.strip() or any((page_text or "").strip() for page_text in page_texts))
    mime_types = {"png": "image/png", "jpg": "image/jpeg", "jpeg": "image/jpeg", "pdf": "application/pdf"}
    is_image = doc["ext"] in ("png", "jpg", "jpeg")
    source_path = os.path.join(upload_dir(), doc["stored_name"])
    tables = pdf_processor.extract_pdf_tables(source_path) if doc["ext"] == "pdf" else []
    if (doc["ext"] in mime_types and config.GEMINI_VISION_FALLBACK and ai.available()
            and (is_image or not has_readable_text)):
        try:
            with open(source_path, "rb") as source_file:
                media_bytes = source_file.read()
        except OSError as error:
            raise ValueError("The original upload is unavailable for Gemini Vision extraction.") from error
        data = ai.extract_invoice_with_media(text, page_texts, media_bytes, mime_types[doc["ext"]], tables)
    else:
        data = ai.extract_invoice(text, page_texts, tables)
        if not has_readable_text and doc["ext"] in mime_types:
            if config.GEMINI_VISION_FALLBACK and not ai.available():
                data["extraction_error"] = (
                    "No readable text was extracted. Tesseract OCR is unavailable and Gemini Vision is not configured."
                )
            else:
                data["extraction_error"] = (
                    "No readable text was extracted. Enable Gemini Vision fallback or install/configure Tesseract OCR."
                )
    if data.get("extraction_error") and not any(
        data.get(field) not in (None, "", [])
        for field in ("invoice_number", "vendor", "invoice_date", "subtotal", "total", "line_items")
    ):
        raise ValueError(str(data["extraction_error"]))
    return save_invoice(doc_id, data, inv_id=inv_id)


def parse_invoice_number(value, label):
    number = parse_decimal(value)
    if value not in (None, "") and number is None:
        raise ValueError(f"{label} must be a valid finite number.")
    return number


@app.post("/api/invoices/recheck")
def api_invoice_recheck():
    payload = request.get_json(silent=True)
    if not isinstance(payload, dict):
        return jsonify(error="Invoice data must be a JSON object."), 400
    invoice = payload.get("invoice", payload)
    if not isinstance(invoice, dict):
        return jsonify(error="Invoice data must be a JSON object."), 400
    try:
        result = invoice_calculator.validate_invoice(invoice)
    except ValueError as error:
        return jsonify(error=str(error)), 400
    return jsonify(result)

def add_report(title, kind, related, path, summary, status="Ready"):
    rid = ex("insert into reports(title,kind,related_id,file_path,summary,status,created_at) values(?,?,?,?,?,?,?)", (title, kind, related, path, summary, status, now()))
    log_task("Report", title, None, rid, "Completed", summary)
    return rid

def business_invoice_context():
    rows = q("""select invoice_number,vendor,invoice_date,due_date,total,status,decision,checks,created_at,invoice_data
                from invoices order by id desc limit 100""")
    records_by_decision = {"approved": [], "pending": [], "rejected": []}
    totals = {}
    total_counts = {}
    missing_totals = {}
    dates = []
    dated_records = 0
    for row in rows:
        failures = val.failed_checks(fromjson(row["checks"]))
        invoice_data = fromjson(row["invoice_data"])
        currency = invoice_data.get("currency") if isinstance(invoice_data, dict) else None
        currency = str(currency).strip() if currency not in (None, "") else None
        decision = (row["decision"] or "pending").lower()
        group = decision if decision in records_by_decision else "other"
        record = dict(
            invoice_number=row["invoice_number"],
            vendor=row["vendor"],
            invoice_date=row["invoice_date"],
            due_date=row["due_date"],
            total=None if row["total"] is None else str(row["total"]),
            currency=currency,
            status=row["status"],
            decision=decision,
            failed_checks=[check["name"] for check in failures],
            created_at=row["created_at"],
        )
        records_by_decision.setdefault(group, []).append(record)
        if row["invoice_date"]:
            dated_records += 1
            try:
                dates.append(dt.date.fromisoformat(str(row["invoice_date"])[:10]))
            except ValueError:
                pass
        if currency:
            key = (group, currency)
            try:
                amount = Decimal(str(row["total"])) if row["total"] is not None else None
            except InvalidOperation:
                amount = None
            if amount is not None and amount.is_finite():
                totals[key] = totals.get(key, Decimal("0")) + amount
                total_counts[key] = total_counts.get(key, 0) + 1
            else:
                missing_totals[key] = missing_totals.get(key, 0) + 1

    date_range = (
        f"{min(dates).isoformat()} through {max(dates).isoformat()}"
        if dates else "unavailable (no valid stored invoice dates)"
    )
    summary = [
        f"Today: {dt.date.today().isoformat()}",
        f"Summary date range: {date_range}.",
        f"Invoice dates are available for {len(dates)} of {len(rows)} records; {len(rows) - len(dates)} are missing or unrecognized.",
        "Stored invoice records (newest first; up to 100). Totals below were calculated in Python using Decimal, are authoritative, and must not be recalculated from rows; currencies are kept separate. Records without a stored currency or valid total are excluded from currency totals.",
    ]
    for decision in ("approved", "pending", "rejected", "other"):
        records = records_by_decision.get(decision, [])
        summary.append(f"{decision.title()} invoices ({len(records)} records):")
        currency_totals = [
            (
                f"{currency}: known subtotal {amount:.2f} from {total_counts[(bucket, currency)]} records; "
                f"{missing_totals[(bucket, currency)]} records have missing or invalid totals, so a complete total is unavailable"
                if missing_totals.get((bucket, currency), 0)
                else f"{currency}: {amount:.2f} from {total_counts[(bucket, currency)]} records"
            )
            for (bucket, currency), amount in sorted(totals.items())
            if bucket == decision
        ]
        summary.append(
            "Totals by stored currency: " + ("; ".join(currency_totals) if currency_totals else "not available")
        )
        summary.append(json.dumps(records, ensure_ascii=False))
    return "\n".join(summary)

# ---------------- Dashboard ----------------
@app.route("/")
def home():
    return render_template("home.html")

@app.route("/dashboard")
def dashboard():
    invoices_today = dt.date.today().isoformat()
    invoice_rows = q("select id,invoice_number,status,decision,checks,verified_at from invoices order by id desc")
    failed_checks = lambda row: sum(1 for check in fromjson(row["checks"])
                                    if isinstance(check, dict) and check.get("status") == "fail")
    pending = [row for row in invoice_rows if row["status"] == "Review" and row["decision"] == "pending"]
    problematic = [row for row in invoice_rows if failed_checks(row)]
    stats = dict(
        review=len(pending),
        verified_today=sum(1 for row in invoice_rows if row["status"] == "Verified"
                           and (row["verified_at"] or "").startswith(invoices_today)),
        inv=len(invoice_rows),
        problems=len(problematic),
    )

    alerts = []
    if pending:
        alerts.append(dict(text=f"{len(pending)} invoice(s) need your review.",
                           url=url_for("invoice_detail", iid=pending[0]["id"]), kind="warn"))
    if problematic:
        alerts.append(dict(text=f"{len(problematic)} invoice(s) have failed validation checks.",
                           url=url_for("invoice_detail", iid=problematic[0]["id"]), kind="bad"))
    unreadable = q("select count(*) c from documents where status='Needs OCR'", one=True)["c"]
    if unreadable:
        alerts.append(dict(text=f"{unreadable} document(s) have no readable text.",
                           url=url_for("documents", status="Needs OCR"), kind="warn"))

    activity_rows = q("""select t.id,t.title,t.created_at,t.ref_id,
                                i.invoice_number,i.status invoice_status,i.checks
                         from ai_tasks t join invoices i on i.id=t.ref_id
                         where t.task_type='Invoice' order by t.id desc limit 8""")
    recent = []
    for row in activity_rows:
        number = row["invoice_number"] or f"#{row['ref_id']}"
        title = (row["title"] or "").lower()
        if "approved" in title:
            label = f"{number} approved"
        elif "reject" in title:
            label = f"{number} rejected"
        else:
            failed = failed_checks(row)
            if failed:
                label = f"{number} failed {failed} check(s)"
            elif row["invoice_status"] == "Verified":
                label = f"{number} verified"
            else:
                label = f"{number} needs review"
        recent.append(dict(label=label, created_at=row["created_at"],
                           url=url_for("invoice_detail", iid=row["ref_id"])))
    return render_template("dashboard.html", stats=stats, recent=recent, alerts=alerts)

# ---------------- Workspace (chat) ----------------
@app.route("/workspace")
def workspace():
    return redirect(url_for("ask_ai"))

@app.route("/workflows")
def specialist_workflows():
    return render_template(
        "workflows.html",
        docs=q("select id,filename,doc_type from documents order by id desc"),
        workflow_types=[(key, value[0]) for key, value in ai.WORKFLOWS.items()],
    )

@app.post("/api/workflows")
def api_workflow():
    data = request.get_json(silent=True)
    if not isinstance(data, dict):
        return jsonify(error="Send workflow details as JSON."), 400
    if not isinstance(data.get("question", ""), str):
        return jsonify(error="Question must be text."), 400
    try:
        doc_id = int(data.get("doc_id"))
    except (TypeError, ValueError):
        return jsonify(error="Select a document first."), 400
    doc = q("select * from documents where id=?", (doc_id,), one=True)
    if not doc:
        return jsonify(error="Selected document was not found."), 404
    pages = q(
        "select page_number,text from document_pages where document_id=? order by page_number",
        (doc_id,),
    )
    source_text = "\n\n".join(f"[Page {page['page_number']}]\n{page['text']}" for page in pages)
    if not source_text:
        source_text = doc["text"] or ""
    if not source_text.strip():
        return jsonify(error="This document has no readable text. Re-process it after setting up OCR, then try again."), 422
    try:
        result = ai.run_workflow(
            data.get("workflow"), source_text, data.get("question", ""), setting("language")
        )
    except ValueError as error:
        return jsonify(error=str(error)), 400
    title = ai.WORKFLOWS[data["workflow"]][0]
    task_status = "Completed" if ai.available() else "Unavailable"
    task_id = log_task(title, f"{title} - {doc['filename']}", doc_id, None, task_status, result)
    source_pages = {int(number) for number in re.findall(r"\[Page\s+(\d+)\]", result, re.I)}
    if pages:
        valid_pages = source_pages.intersection({page["page_number"] for page in pages})
        selected_pages = [page for page in pages if not valid_pages or page["page_number"] in valid_pages][:10]
        sources = [{
            "page": page["page_number"],
            "excerpt": " ".join((page["text"] or "").split())[:240],
            "url": url_for("document_file", did=doc_id)
            + (f"#page={page['page_number']}" if doc["ext"] == "pdf" else ""),
        } for page in selected_pages]
    else:
        sources = [{"page": None, "excerpt": " ".join(source_text.split())[:240],
                    "url": url_for("document_file", did=doc_id)}]
    return jsonify(result=result, task_id=task_id, sources=sources)

@app.post("/api/chat")
def api_chat():
    d = request.get_json(silent=True)
    if not isinstance(d, dict) or not isinstance(d.get("message"), str):
        return jsonify(error="Send a message as JSON text."), 400
    msg, doc_id = d["message"].strip(), d.get("doc_id")
    if not msg: return jsonify(reply="Please type a request.")
    if doc_id not in (None, ""):
        try:
            doc_id = int(doc_id)
        except (TypeError, ValueError):
            return jsonify(error="Invalid document selection."), 400
        doc = q("select text from documents where id=?", (doc_id,), one=True)
        if not doc:
            return jsonify(error="Selected document was not found."), 404
    else:
        doc = None
    session_id = d.get("session_id")
    if session_id in (None, ""):
        recent_session = q("select id from chat_sessions order by updated_at desc,id desc limit 1", one=True)
        session_id = recent_session["id"] if recent_session else ex(
            "insert into chat_sessions(title,created_at,updated_at) values(?,?,?)",
            ("New chat", now(), now()),
        )
    try:
        session_id = int(session_id)
    except (TypeError, ValueError):
        return jsonify(error="Invalid chat selection."), 400
    session = q("select id from chat_sessions where id=?", (session_id,), one=True)
    if not session:
        return jsonify(error="Selected chat was not found."), 404
    message_time = now()
    latest_message = q(
        "select id,role,content from messages where session_id=? order by id desc limit 1",
        (session_id,),
        one=True,
    )
    is_retry = bool(
        latest_message
        and latest_message["role"] == "user"
        and latest_message["content"] == msg
    )
    history_query = "select role,content from messages where session_id=?"
    history_params = [session_id]
    if is_retry:
        history_query += " and id<?"
        history_params.append(latest_message["id"])
    hist = [dict(r) for r in q(
        history_query + " order by id desc limit 8",
        tuple(history_params),
    )][::-1]
    user_count = q(
        "select count(*) as count from messages where session_id=? and role='user'",
        (session_id,),
        one=True,
    )["count"]
    if not is_retry:
        ex(
            "insert into messages(role,content,created_at,session_id) values('user',?,?,?)",
            (msg, message_time, session_id),
        )
    if not user_count and not is_retry:
        title = " ".join(msg.split())[:48]
        ex("update chat_sessions set title=?,updated_at=? where id=?", (title, message_time, session_id))
    context = business_invoice_context()
    if doc:
        context += "\n\nSelected document:\n" + (doc["text"] or "")
    try:
        reply = ai.chat(hist, msg, context, setting("language")) or \
            "Gemini is not configured yet. Add GEMINI_API_KEY to .env to enable business-data questions."
    except ai.GeminiError as error:
        return jsonify(error=str(error)), 502
    task_id = log_task("Chat", msg[:60], int(doc_id) if doc_id else None, None, "Completed", reply)
    reply_time = now()
    ex(
        "insert into messages(role,content,created_at,session_id) values('assistant',?,?,?)",
        (reply, reply_time, session_id),
    )
    ex("update chat_sessions set updated_at=? where id=?", (reply_time, session_id))
    return jsonify(
        reply_html=str(render_markdown(reply)),
        task_id=task_id,
        session_id=session_id,
    )

# ---------------- Documents ----------------
@app.route("/documents")
def documents():
    params = {"tab": "files", "q": request.args.get("q", "")}
    status = request.args.get("status", "").strip()
    if status:
        params["status"] = status
    return redirect(url_for("invoices", **params))

@app.post("/documents/upload")
def documents_upload():
    for f in request.files.getlist("files"):
        try:
            did = process_upload(f)
            doc = q("select processing_error from documents where id=?", (did,), one=True)
            if doc and doc["processing_error"]:
                flash(f"Uploaded {f.filename}, but OCR needs setup: {doc['processing_error']}")
            else:
                flash(f"Uploaded {f.filename}")
        except ValueError as e:
            flash(str(e))
    return redirect(url_for("documents"))

@app.post("/documents/<int:did>/reprocess")
def document_reprocess(did):
    doc = q("select * from documents where id=?", (did,), one=True) or abort(404)
    try:
        status = reprocess_document(doc)
    except pdf_processor.OCRUnavailableError as error:
        ex("update documents set processing_error=?,status='Needs OCR' where id=?", (str(error), did))
        flash(f"OCR is still unavailable: {error}")
    else:
        flash("Document extraction refreshed." if status == "Processed" else "No readable text found; check the file or OCR setup.")
    return redirect(url_for("invoices", tab="files", doc=did))

@app.route("/documents/<int:did>")
def document_detail(did):
    return redirect(url_for("invoices", tab="files", doc=did))

@app.route("/documents/<int:did>/view")
def document_view(did):
    doc = q("select * from documents where id=?", (did,), one=True) or abort(404)
    return render_template("document_view.html", doc=doc, search=request.args.get("q", "").strip())

@app.route("/documents/<int:did>/file")
def document_file(did):
    doc = q("select * from documents where id=?", (did,), one=True) or abort(404)
    return send_file(os.path.join(upload_dir(), doc["stored_name"]), download_name=doc["filename"], as_attachment=bool(request.args.get("dl")))

@app.post("/documents/<int:did>/rename")
def document_rename(did):
    n = secure_filename(request.form.get("name", ""))
    if n: ex("update documents set filename=? where id=?", (n, did))
    return redirect(url_for("document_detail", did=did))

@app.post("/documents/<int:did>/delete")
def document_delete(did):
    doc = q("select * from documents where id=?", (did,), one=True) or abort(404)
    try: os.remove(os.path.join(upload_dir(), doc["stored_name"]))
    except OSError: pass
    for t in ("invoice_escalations", "invoices", "expenses", "ai_tasks"): ex(f"delete from {t} where document_id=?", (did,))
    ex("delete from document_pages where document_id=?", (did,))
    ex("delete from documents where id=?", (did,))
    flash("Document and associated data deleted"); return redirect(url_for("documents"))

# ---------------- Invoices ----------------
@app.route("/invoices")
def invoices():
    c = lambda s: q(s, one=True)["c"]
    stats = dict(total=c("select count(*) c from invoices"), verified=c("select count(*) c from invoices where status='Verified'"),
                 review=c("select count(*) c from invoices where status='Review' and decision='pending'"),
                 dups=c("select count(*) c from invoices where checks like '%Invoice number already exists%'"))
    tab = request.args.get("tab", "invoices")
    if tab not in ("invoices", "files"):
        tab = "invoices"
    filters = {"review": "status='Review' and decision='pending'", "verified": "status='Verified'",
               "approved": "decision='approved'", "rejected": "decision='rejected'"}
    invoice_filter = request.args.get("filter", "all")
    sql, args = "select * from invoices", []
    if invoice_filter in filters:
        sql += " where " + filters[invoice_filter]
    search = request.args.get("q", "").strip()
    if search:
        sql += (" and " if " where " in sql else " where ") + "(invoice_number like ? or vendor like ?)"
        args.extend((f"%{search}%", f"%{search}%"))
    rows = q(sql + " order by id desc", args)

    file_status = request.args.get("status", "").strip()
    if file_status not in ("Processed", "Needs OCR"):
        file_status = ""
    file_sql, file_args = "select * from documents", []
    file_clauses = []
    if search:
        file_clauses.append("filename like ?")
        file_args.append(f"%{search}%")
    if file_status:
        file_clauses.append("status=?")
        file_args.append(file_status)
    if file_clauses:
        file_sql += " where " + " and ".join(file_clauses)
    files = q(file_sql + " order by id desc", file_args)
    selected_file = None
    selected_tasks = []
    selected_id = request.args.get("doc", type=int)
    if selected_id:
        selected_file = q("select * from documents where id=?", (selected_id,), one=True) or abort(404)
        selected_tasks = q("select * from ai_tasks where document_id=? order by id desc", (selected_id,))
    selected_pages = q(
        "select page_number,text from document_pages where document_id=? order by page_number",
        (selected_id,),
    ) if selected_id else []
    escalations = q("""select e.id,e.invoice_id,e.status,e.created_at,i.invoice_number
                       from invoice_escalations e left join invoices i on i.id=e.invoice_id
                       where e.status='Pending handoff' order by e.id desc""")
    return render_template("invoices.html", stats=stats, rows=rows, files=files, selected_file=selected_file,
                           selected_tasks=selected_tasks, tab=tab, invoice_filter=invoice_filter,
                           file_status=file_status, search=search,
                           escalations=escalations, selected_pages=selected_pages)

@app.route("/invoices/add", methods=["GET", "POST"])
@app.route("/check-invoice", methods=["GET", "POST"])
def invoice_add():
    if request.method == "GET":
        placeholders = ",".join("?" for _ in document_classifier.BILL_TYPES)
        docs = q(
            f"select id,filename from documents where doc_type in ({placeholders}) order by id desc",
            document_classifier.BILL_TYPES,
        )
        return render_template("invoice_add.html", docs=docs, selected_doc=request.args.get("doc"))
    mode = request.form.get("mode")
    try:
        if mode == "upload":
            iid = run_invoice(process_upload(request.files["file"]))
        elif mode == "existing":
            iid = run_invoice(int(request.form["doc_id"]))
        else:
            g = request.form.get
            n = lambda k: parse_invoice_number(g(k), k.replace("_", " ").title())
            iid = save_invoice(None, dict(invoice_number=g("invoice_number"), vendor=g("vendor"), invoice_date=g("invoice_date"), due_date=g("due_date"),
                                          subtotal=n("subtotal"), tax=n("tax"), total=n("total"), line_items=[]), source="manual")
    except (ValueError, KeyError) as e:
        flash(str(e) or "Please choose a file"); return redirect(url_for("invoice_add"))
    return redirect(url_for("invoice_detail", iid=iid))

@app.route("/invoices/<int:iid>", methods=["GET", "POST"])
def invoice_detail(iid):
    inv = q("select * from invoices where id=?", (iid,), one=True) or abort(404)
    if request.method == "POST":
        g, act = request.form.get, request.form.get("action")
        if act == "reextract":
            if not inv["document_id"]:
                flash("This invoice has no original document to extract from.")
            else:
                try:
                    run_invoice(inv["document_id"], inv_id=iid)
                except ValueError as error:
                    flash(str(error))
                else:
                    updated = q("select invoice_data from invoices where id=?", (iid,), one=True)
                    extraction = fromjson(updated["invoice_data"]) if updated else {}
                    if extraction.get("extraction_error"):
                        flash(str(extraction["extraction_error"]))
                    else:
                        flash("Re-extraction completed. Review the extracted fields and validation warnings.")
            return redirect(url_for("invoice_detail", iid=iid))
        descriptions = request.form.getlist("line_description")
        quantities = request.form.getlist("line_quantity")
        rates = request.form.getlist("line_rate")
        amounts = request.form.getlist("line_amount")
        line_items = []
        try:
            for index in range(max(map(len, (descriptions, quantities, rates, amounts)), default=0)):
                description = descriptions[index] if index < len(descriptions) else ""
                quantity = quantities[index] if index < len(quantities) else ""
                rate = rates[index] if index < len(rates) else ""
                amount = amounts[index] if index < len(amounts) else ""
                if description.strip() or quantity.strip() or rate.strip() or amount.strip():
                    line_items.append(dict(
                        description=description.strip(),
                        quantity=parse_invoice_number(quantity, "Quantity"),
                        rate=parse_invoice_number(rate, "Rate"),
                        amount=parse_invoice_number(amount, "Line item amount"),
                    ))
            components = []
            for name, rate, amount, taxable_base in zip(
                request.form.getlist("tax_name"),
                request.form.getlist("tax_rate"),
                request.form.getlist("tax_amount"),
                request.form.getlist("taxable_base"),
            ):
                if name.strip() or rate.strip() or amount.strip() or taxable_base.strip():
                    components.append({
                        "name": name.strip() or "Tax",
                        "rate": parse_invoice_number(rate, "Tax rate"),
                        "amount": parse_invoice_number(amount, "Tax amount"),
                        "taxable_base": parse_invoice_number(taxable_base, "Taxable base"),
                    })
            charges = []
            for name, amount in zip(
                request.form.getlist("charge_name"),
                request.form.getlist("charge_amount"),
            ):
                if name.strip() or amount.strip():
                    charges.append({
                        "name": name.strip() or "Additional charge",
                        "amount": parse_invoice_number(amount, "Additional charge"),
                    })
            tax = parse_invoice_number(g("tax"), "Total tax")
            data = dict(
                invoice_number=g("invoice_number"),
                vendor=g("vendor"),
                invoice_date=g("invoice_date"),
                due_date=g("due_date"),
                subtotal=parse_invoice_number(g("subtotal"), "Subtotal"),
                tax=tax,
                total_tax=tax,
                total=parse_invoice_number(g("total"), "Invoice total"),
                seller_tax_id=g("seller_tax_id") or None,
                seller_address=g("seller_address") or None,
                buyer_name=g("buyer_name") or None,
                buyer_tax_id=g("buyer_tax_id") or None,
                buyer_address=g("buyer_address") or None,
                buyer_required=g("buyer_required") == "true",
                purchase_order_number=g("purchase_order_number") or None,
                line_items=line_items,
                tax_components=components,
                discount_amount=parse_invoice_number(g("discount_amount"), "Discount"),
                additional_charges=charges,
                currency=g("currency") or None,
                exchange_rate=parse_invoice_number(g("exchange_rate"), "Exchange rate"),
                conversion_currency=g("conversion_currency") or None,
                converted_total=parse_invoice_number(g("converted_total"), "Converted total"),
                tax_inclusive=True if g("tax_inclusive") == "true" else False if g("tax_inclusive") == "false" else None,
                discount_timing=g("discount_timing") or None,
                paid_amount=parse_invoice_number(g("paid_amount"), "Paid amount"),
                balance_due=parse_invoice_number(g("balance_due"), "Balance due"),
            )
            save_invoice(inv["document_id"], data, inv_id=iid)
        except ValueError as error:
            flash(str(error))
            return redirect(url_for("invoice_detail", iid=iid))
        updated = q("select status,checks from invoices where id=?", (iid,), one=True)
        checks = fromjson(updated["checks"])
        if act == "approve" and not val.can_approve(checks):
            names = ", ".join(check["name"] for check in val.failed_checks(checks))
            flash(f"Approval blocked. Resolve failed checks first: {names}.")
            return redirect(url_for("invoice_detail", iid=iid))
        if act in ("approve", "reject"):
            decision = "approved" if act == "approve" else "rejected"
            ex("update invoices set decision=? where id=?", (decision, iid))
            action_word = "approved" if act == "approve" else "rejected"
            log_task("Invoice", f"Invoice {data['invoice_number']} {action_word} by user", inv["document_id"], iid)
            flash(f"Invoice {action_word}.")
            if act == "approve":
                return redirect(url_for("invoices"))
        else:
            flash("Invoice saved and verification checks re-run.")
        return redirect(url_for("invoice_detail", iid=iid))
    checks = fromjson(inv["checks"])
    invoice_data = fromjson(inv["invoice_data"])
    if not isinstance(invoice_data, dict):
        invoice_data = {}
    invoice_data.setdefault("invoice_number", inv["invoice_number"])
    invoice_data.setdefault("vendor", inv["vendor"])
    invoice_data.setdefault("invoice_date", inv["invoice_date"])
    invoice_data.setdefault("due_date", inv["due_date"])
    invoice_data.setdefault("subtotal", inv["subtotal"])
    invoice_data.setdefault("tax", inv["tax"])
    invoice_data.setdefault("total_tax", inv["tax"])
    invoice_data.setdefault("total", inv["total"])
    invoice_data["line_items"] = fromjson(inv["line_items"])
    components = invoice_data.get("tax_components")
    if isinstance(components, dict):
        components = [
            {"name": name, **(value if isinstance(value, dict) else {"amount": value})}
            for name, value in components.items()
        ]
    if not isinstance(components, list):
        components = []
    if not components:
        for tax_name in ("cgst", "sgst", "igst", "vat", "sales_tax", "service_tax"):
            rate = invoice_data.get(f"{tax_name}_rate")
            amount = invoice_data.get(f"{tax_name}_amount")
            if rate is not None or amount is not None:
                components.append({
                    "name": tax_name.upper(),
                    "rate": rate,
                    "amount": amount,
                    "taxable_base": None,
                })
    invoice_data["tax_components"] = components
    charges = invoice_data.get("additional_charges")
    if isinstance(charges, (int, float, str)) and charges not in ("",):
        charges = [{"name": "Additional charges", "amount": charges}]
    invoice_data["additional_charges"] = charges if isinstance(charges, list) else []
    calculation = invoice_calculator.validate_invoice(invoice_data)
    if calculation["tax_inclusive_inferred"]:
        invoice_data["tax_inclusive"] = calculation["tax_inclusive"]
    invoice_data["tax_components"] = [
        {
            "name": component["name"],
            "rate": parse_decimal(component["rate"]),
            "amount": parse_decimal(component["extracted_amount"])
            if component["extracted_amount"] is not None
            else parse_decimal(component["calculated_amount"]),
            "taxable_base": parse_decimal(component["taxable_base"]),
        }
        for component in calculation["tax_components"]
    ]
    base_currency = {"₹": "INR", "$": "USD", "€": "EUR", "£": "GBP"}.get(
        setting("currency"), setting("currency")
    )
    show_conversion_fields = bool(
        invoice_data.get("currency")
        and str(invoice_data["currency"]).upper() != str(base_currency).upper()
    )
    return render_template("invoice_detail.html", i=inv, checks=checks, line_items=invoice_data["line_items"],
                           invoice_data=invoice_data, calculation=calculation,
                           show_conversion_fields=show_conversion_fields,
                           can_approve=val.can_approve(checks),
                           field_sources=fromjson(inv["field_sources"]),
                           escalations=q("select id,status,created_at from invoice_escalations where invoice_id=? order by id desc", (iid,)),
                           doc=q("select * from documents where id=?", (inv["document_id"],), one=True) if inv["document_id"] else None)

@app.post("/invoices/<int:iid>/report")
def invoice_report(iid):
    inv = q("select * from invoices where id=?", (iid,), one=True) or abort(404)
    path = rep.invoice_report(dict(inv), fromjson(inv["checks"]), setting("currency"), report_dir())
    rid = add_report(f"Invoice verification - {inv['invoice_number']}", "Invoice", iid, path, f"Status: {inv['status']}; decision: {inv['decision']}")
    return redirect(url_for("report_download", rid=rid))

@app.post("/invoices/<int:iid>/escalate")
def invoice_escalate(iid):
    inv = q("select * from invoices where id=?", (iid,), one=True) or abort(404)
    doc = q("select filename from documents where id=?", (inv["document_id"],), one=True) if inv["document_id"] else None
    invoice = dict(inv)
    invoice["line_items"] = fromjson(inv["line_items"])
    failures = val.failed_checks(fromjson(inv["checks"]))
    package = escalation_service.build_package(invoice, failures, doc["filename"] if doc else None)
    eid = ex("insert into invoice_escalations(invoice_id,document_id,package_json,status,created_at) values(?,?,?,?,?)",
             (iid, inv["document_id"], json.dumps(package), "Pending handoff", now()))
    log_task("Escalation", f"Accountant review {inv['invoice_number'] or iid}", inv["document_id"], eid,
             "Pending handoff", json.dumps(failures))
    flash(f"Escalation #{eid} saved for accountant handoff.")
    return redirect(url_for("invoice_detail", iid=iid))

@app.route("/escalations")
def escalations():
    return redirect(url_for("reports", tab="history", _anchor="handoffs"))

# ---------------- Expenses ----------------
@app.route("/expenses")
def expenses():
    rows = q("select * from expenses order by date desc,id desc")
    total = sum(row["amount"] or 0 for row in rows)
    categories = {}
    for row in rows:
        category = row["category"] or "Other"
        categories[category] = categories.get(category, 0) + (row["amount"] or 0)
    highest = max(categories.items(), key=lambda item: item[1]) if categories else ("Other", 0)
    dates = [row["date"] for row in rows if row["date"]]
    current_month = dt.date.today().strftime("%Y-%m")
    monthly = sum(row["amount"] or 0 for row in rows if str(row["date"]).startswith(current_month))
    stats = dict(total=total, monthly=monthly, highest_category=highest[0], highest_amount=highest[1],
                 count=len(rows), categories=categories)
    tab = request.args.get("tab", "list")
    if tab not in ("list", "add", "report"):
        tab = "list"
    return render_template("expenses.html", rows=rows, stats=stats, categories=CATEGORIES, tab=tab)

def add_expense(doc_id, d):
    ex("insert into expenses(document_id,merchant,date,amount,category,payment_method,created_at) values(?,?,?,?,?,?,?)",
       (doc_id, d.get("merchant"), d.get("date"), ai.num(d.get("amount")), d.get("category") or "Other", d.get("payment_method"), now()))

@app.post("/expenses/add")
def expense_add():
    mode = request.form.get("mode")
    try:
        if mode == "receipt":
            did = process_upload(request.files["file"])
            add_expense(did, ai.extract_expense(q("select text from documents where id=?", (did,), one=True)["text"] or ""))
            log_task("Expense", "Receipt processed", did)
        elif mode == "import":
            import pandas as pd
            f = request.files["file"]; df = pd.read_csv(f) if f.filename.lower().endswith("csv") else pd.read_excel(f)
            df.columns = [c.strip().lower() for c in df.columns]
            for _, r in df.iterrows():
                add_expense(None, dict(merchant=str(r.get("merchant", "")), date=str(r.get("date", ""))[:10], amount=r.get("amount"),
                                       category=r.get("category") if r.get("category") in CATEGORIES else ai.guess_category(str(r.get("merchant", "")) + " " + str(r.get("category", "")))))
            log_task("Expense", f"Imported {len(df)} expenses")
        else:
            add_expense(None, dict(request.form)); log_task("Expense", f"Added expense {request.form.get('merchant')}")
        flash("Expense added")
    except Exception as e:
        flash(f"Could not add expense: {e}")
    return redirect(url_for("expenses"))

@app.post("/expenses/<int:eid>/update")
def expense_update(eid):
    ex("update expenses set category=? where id=?", (request.form.get("category"), eid)); return redirect(url_for("expenses"))

@app.post("/expenses/<int:eid>/delete")
def expense_delete(eid):
    ex("delete from expenses where id=?", (eid,)); return redirect(url_for("expenses"))

@app.post("/expenses/report")
def expense_report():
    s, e, fmt = request.form.get("start") or "0000-00-00", request.form.get("end") or "9999-99-99", request.form.get("fmt", "pdf")
    rows = [r for r in q("select * from expenses order by date") if s <= (r["date"] or "9999")[:10] <= e or not r["date"]]
    path = rep.expense_report(rows, s, e, fmt, setting("currency"), report_dir())
    rid = add_report(f"Expense summary {s} to {e}", "Expense", None, path, f"{len(rows)} transactions, total {money(sum(r['amount'] or 0 for r in rows))}")
    return redirect(url_for("report_download", rid=rid))

# ---------------- Document Assistant ----------------
@app.route("/ask")
def ask_ai():
    docs = q("select id,filename,doc_type from documents order by id desc")
    document_id = request.args.get("doc")
    if request.args.get("new") == "1":
        session_id = ex(
            "insert into chat_sessions(title,created_at,updated_at) values(?,?,?)",
            ("New chat", now(), now()),
        )
        return redirect(url_for("ask_ai", session_id=session_id, doc=document_id) if document_id
                        else url_for("ask_ai", session_id=session_id))

    try:
        requested_id = int(request.args.get("session_id", "0"))
    except (TypeError, ValueError):
        requested_id = 0
    active_session = q("select * from chat_sessions where id=?", (requested_id,), one=True)
    if not active_session:
        active_session = q("select * from chat_sessions order by updated_at desc,id desc limit 1", one=True)
    if not active_session:
        session_id = ex(
            "insert into chat_sessions(title,created_at,updated_at) values(?,?,?)",
            ("New chat", now(), now()),
        )
        return redirect(url_for("ask_ai", session_id=session_id, doc=document_id) if document_id
                        else url_for("ask_ai", session_id=session_id))

    session_id = active_session["id"]
    tab = request.args.get("tab") or ("document" if document_id else "chat")
    if tab not in ("chat", "document"):
        tab = "chat"
    return render_template(
        "ask.html",
        docs=docs,
        sel=document_id,
        tab=tab,
        msgs=[
            {
                **dict(message),
                "rendered_content": (
                    render_markdown(message["content"])
                    if message["role"] == "assistant"
                    else None
                ),
            }
            for message in q(
                "select * from messages where session_id=? order by id desc limit 20",
                (session_id,),
            )[::-1]
        ],
        sessions=q("select id,title from chat_sessions order by updated_at desc,id desc limit 8"),
        active_session=active_session,
    )

@app.post("/ask/<int:session_id>/delete")
def ask_delete_session(session_id):
    if not q("select id from chat_sessions where id=?", (session_id,), one=True):
        abort(404)
    try:
        active_id = int(request.form.get("active_session_id", "0"))
    except (TypeError, ValueError):
        active_id = 0
    if not delete_chat_session_record(session_id):
        abort(404)

    active_session = q("select id from chat_sessions where id=?", (active_id,), one=True)
    if active_session:
        flash("Chat deleted")
        return redirect(url_for("ask_ai", session_id=active_id))

    next_session = q("select id from chat_sessions order by updated_at desc,id desc limit 1", one=True)
    if not next_session:
        next_id = ex(
            "insert into chat_sessions(title,created_at,updated_at) values(?,?,?)",
            ("New chat", now(), now()),
        )
    else:
        next_id = next_session["id"]
    flash("Chat deleted")
    return redirect(url_for("ask_ai", session_id=next_id))

@app.route("/assistant")
def assistant():
    return redirect(url_for("ask_ai", doc=request.args.get("doc")) if request.args.get("doc") else url_for("ask_ai"))

@app.post("/api/assistant")
def api_assistant():
    d = request.get_json(force=True)
    doc = q("select * from documents where id=?", (d.get("doc_id"),), one=True)
    if not doc: return jsonify(error="Select a document first"), 400
    action = d.get("action", "ask")
    page_rows = q(
        "select page_number,text from document_pages where document_id=? order by page_number",
        (doc["id"],),
    )
    source_text = "\n\n".join(
        f"[Page {row['page_number']}]\n{row['text']}" for row in page_rows
    ) or (doc["text"] or "")
    res = ai.doc_action(source_text, action, d.get("question", ""), setting("language"))
    cited_pages = {int(page_number) for page_number in re.findall(r"\[Page\s+(\d+)\]", res, re.I)}
    if page_rows:
        available_citations = cited_pages.intersection({row["page_number"] for row in page_rows})
        chosen_pages = [row for row in page_rows if not available_citations or row["page_number"] in available_citations][:10]
        sources = [
            {
                "page": row["page_number"],
                "excerpt": " ".join((row["text"] or "").split())[:240],
                "url": url_for("document_file", did=doc["id"])
                + (f"#page={row['page_number']}" if doc["ext"] == "pdf" else ""),
            }
            for row in chosen_pages
        ]
    else:
        sources = [{
            "page": None,
            "excerpt": " ".join((doc["text"] or "").split())[:240],
            "url": url_for("document_file", did=doc["id"]),
        }]
    tid = log_task("Document analysis", f"{action.title()} - {doc['filename']}", doc["id"], None, "Completed", res)
    return jsonify(result=res, task_id=tid, legal=doc["doc_type"] in ("Agreement", "Policy"), sources=sources)

@app.post("/api/assistant/report/<int:tid>")
def assistant_report(tid):
    t = q("select * from ai_tasks where id=?", (tid,), one=True) or abort(404)
    doc = q("select filename from documents where id=?", (t["document_id"],), one=True)
    if t["task_type"] == "Chat":
        path = rep.chat_report(t["title"] or "Assistant answer", t["result"] or "", report_dir())
        report_kind = "Chat"
    else:
        path = rep.analysis_report(t["title"], doc["filename"] if doc else "-", t["title"], t["result"] or "", report_dir())
        report_kind = "Document analysis"
    rid = add_report(t["title"], report_kind, tid, path, (t["result"] or "")[:200])
    return jsonify(url=url_for("report_download", rid=rid))

# ---------------- Reports / History / Analytics ----------------
def _report_datetime(value):
    if not value:
        return None
    try:
        return dt.datetime.strptime(str(value)[:16], "%Y-%m-%d %H:%M")
    except ValueError:
        return None

def _report_period_data(period, now=None):
    now = now or dt.datetime.now()
    period_days = {"7": 7, "30": 30, "90": 90}.get(period)
    if period not in ("7", "30", "90", "all"):
        period = "30"
        period_days = 30

    invoices = []
    for row in q("""select invoice_number,vendor,invoice_date,total,status,checks,created_at,verified_at
                    from invoices order by created_at desc"""):
        item = dict(row)
        item["created_dt"] = _report_datetime(item.get("created_at"))
        item["verified_dt"] = _report_datetime(item.get("verified_at"))
        item["failures"] = val.failed_checks(fromjson(item.get("checks")))
        invoices.append(item)

    period_start = None
    previous_start = None
    if period_days:
        period_start = (now.date() - dt.timedelta(days=period_days - 1))
        previous_start = period_start - dt.timedelta(days=period_days)

    current = [
        item for item in invoices
        if period_start is None
        or (item["created_dt"] and period_start <= item["created_dt"].date() <= now.date())
    ]
    previous = [
        item for item in invoices
        if previous_start and item["created_dt"]
        and previous_start <= item["created_dt"].date() < period_start
    ]

    def summarize(items):
        failed = [check for item in items for check in item["failures"]]
        durations = [
            (item["verified_dt"] - item["created_dt"]).total_seconds() / 60
            for item in items
            if item.get("status") == "Verified" and item["created_dt"] and item["verified_dt"]
            and item["verified_dt"] > item["created_dt"]
        ]
        verified = sum(item.get("status") == "Verified" for item in items)
        return {
            "checked": len(items),
            "verified": verified,
            "verified_rate": verified / len(items) * 100 if items else None,
            "problem_count": len(failed),
            "problem_types": Counter(check.get("name") or "Unspecified check" for check in failed),
            "average_minutes": sum(durations) / len(durations) if durations else None,
        }

    current_summary = summarize(current)
    previous_summary = summarize(previous) if period_days else None

    def change(current_value, previous_value, metric):
        if previous_summary is None:
            return {"text": "→ No previous period available", "tone": "neutral"}
        if current_value is None or previous_value is None:
            message = "→ Review duration unavailable" if metric == "time" else "→ No invoice data to compare"
            return {"text": message, "tone": "neutral"}
        difference = current_value - previous_value
        if abs(difference) < 0.05:
            return {"text": "→ No change vs previous period", "tone": "neutral"}
        arrow = "↑" if difference > 0 else "↓"
        if metric == "checked":
            tone = "good" if difference > 0 else "bad"
            if previous_value:
                amount = f"{abs(difference) / previous_value * 100:.0f}%"
            else:
                amount = "New activity"
        elif metric == "rate":
            tone = "good" if difference > 0 else "bad"
            amount = f"{abs(difference):.0f} pts"
        elif metric == "problems":
            tone = "bad" if difference > 0 else "good"
            amount = f"{abs(difference):g}"
        else:
            tone = "good" if difference < 0 else "bad"
            amount = f"{abs(difference):.1f} min"
        return {"text": f"{arrow} {amount} vs previous period", "tone": tone}

    def metric(value, previous_value, summary_key, metric_kind, display):
        previous_number = previous_value.get(summary_key) if previous_value else None
        return {
            "value": display,
            "change": change(value, previous_number, metric_kind),
        }

    checked = current_summary["checked"]
    rate = current_summary["verified_rate"]
    problems = current_summary["problem_count"]
    avg_minutes = current_summary["average_minutes"]
    metrics = [
        {
            "label": "Invoices checked",
            **metric(checked, previous_summary, "checked", "checked", f"{checked:,}"),
        },
        {
            "label": "Verified rate",
            **metric(rate, previous_summary, "verified_rate", "rate", f"{rate:.0f}%" if rate is not None else "—"),
        },
        {
            "label": "Problems found",
            **metric(problems, previous_summary, "problem_count", "problems", f"{problems:,}"),
        },
        {
            "label": "Avg. review time",
            **metric(avg_minutes, previous_summary, "average_minutes", "time",
                     f"{avg_minutes:.1f} min" if avg_minutes is not None else "—"),
        },
    ]

    today = now.date()
    current_week = today - dt.timedelta(days=today.weekday())
    first_week = current_week - dt.timedelta(weeks=5)
    weekly = [
        {"label": f"W{index + 1}", "verified": 0, "problems": 0}
        for index in range(6)
    ]
    for item in invoices:
        if not item["created_dt"]:
            continue
        day = item["created_dt"].date()
        offset = (day - first_week).days
        if 0 <= offset < 42:
            week = weekly[offset // 7]
            if item.get("status") == "Verified":
                week["verified"] += 1
            else:
                week["problems"] += 1
    maximum_week = max((week["verified"] + week["problems"] for week in weekly), default=0)
    chart_max = max(4, ((maximum_week + 3) // 4) * 4)
    for week in weekly:
        week["verified_height"] = week["verified"] / chart_max * 100
        week["problems_height"] = week["problems"] / chart_max * 100

    top_problems = [
        {"label": name, "count": count}
        for name, count in current_summary["problem_types"].most_common(4)
    ]
    problem_max = max((item["count"] for item in top_problems), default=1)
    for problem in top_problems:
        problem["width"] = problem["count"] / problem_max * 100

    return {
        "period": period,
        "metrics": metrics,
        "weekly": weekly,
        "chart_max": chart_max,
        "top_problems": top_problems,
        "invoices": current,
    }

@app.route("/reports")
def reports():
    report_rows = q("select * from reports order by id desc")
    history_rows = q("""select t.*,d.filename from ai_tasks t
                        left join documents d on d.id=t.document_id order by t.id desc""")
    escalation_rows = [dict(row) for row in q("""select e.*,i.invoice_number,i.vendor,i.total,d.filename
                                                 from invoice_escalations e
                                                 left join invoices i on i.id=e.invoice_id
                                                 left join documents d on d.id=e.document_id
                                                 order by e.id desc""")]
    for row in escalation_rows:
        row["package"] = fromjson(row["package_json"])

    invoice_status = {}
    failed_counts = {}
    for row in q("select status,checks from invoices"):
        invoice_status[row["status"] or "Unknown"] = invoice_status.get(row["status"] or "Unknown", 0) + 1
        for check in val.failed_checks(fromjson(row["checks"])):
            name = check.get("name") or "Unspecified check"
            failed_counts[name] = failed_counts.get(name, 0) + 1
    activity_by_day = {}
    for row in q("select created_at from ai_tasks where created_at is not null order by id desc limit 200"):
        day = row["created_at"][:10]
        activity_by_day[day] = activity_by_day.get(day, 0) + 1
    expense_categories = [
        (row["category"] or "Other", float(row["total"] or 0))
        for row in q("select category,sum(amount) total from expenses group by category order by total desc")
    ]
    document_types = [
        (row["doc_type"] or "Other", row["count"])
        for row in q("select doc_type,count(*) count from documents group by doc_type order by count desc")
    ]
    document_statuses = [
        (row["status"] or "Unknown", row["count"])
        for row in q("select status,count(*) count from documents group by status order by count desc")
    ]
    task_types = [
        (row["task_type"] or "Other", row["count"])
        for row in q("select task_type,count(*) count from ai_tasks group by task_type order by count desc")
    ]
    insights = {
        "Invoices by status": sorted(invoice_status.items()),
        "Most common failed checks": sorted(failed_counts.items(), key=lambda item: (-item[1], item[0]))[:8],
        "Activity over time": sorted(activity_by_day.items()),
        "Expense totals by category": expense_categories,
        "Documents by type": document_types,
        "Document processing status": document_statuses,
        "Tasks by type": task_types,
    }
    period = request.args.get("period", "30")
    dashboard = _report_period_data(period)
    period = dashboard["period"]
    tab = request.args.get("tab", "reports")
    if tab not in ("reports", "history", "insights"):
        tab = "reports"
    return render_template("reports.html", rows=report_rows, history_rows=history_rows,
                           escalation_rows=escalation_rows, insights=insights, tab=tab,
                           dashboard=dashboard, period=period)

@app.route("/reports/export")
def report_export():
    dashboard = _report_period_data(request.args.get("period", "30"))
    output = io.StringIO()
    writer = csv.writer(output)
    writer.writerow(["Invoice number", "Vendor", "Invoice date", "Total", "Status", "Problems"])
    for item in dashboard["invoices"]:
        cells = [item.get("invoice_number"), item.get("vendor"), item.get("invoice_date")]
        safe_cells = []
        for value in cells:
            text = "" if value is None else str(value)
            safe_cells.append("'" + text if text.startswith(("=", "+", "-", "@", "\t", "\r")) else text)
        writer.writerow(safe_cells + [
            item.get("total"),
            item.get("status"),
            "; ".join(check.get("name") or "Unspecified check" for check in item["failures"]),
        ])
    filename = f"invoice-report-{dashboard['period']}-days.csv"
    return Response(
        output.getvalue(),
        mimetype="text/csv",
        headers={"Content-Disposition": f'attachment; filename="{filename}"'},
    )

@app.route("/reports/<int:rid>/download")
def report_download(rid):
    r = q("select * from reports where id=?", (rid,), one=True) or abort(404)
    return send_file(r["file_path"], as_attachment=True, download_name=os.path.basename(r["title"]).replace(" ", "_") + os.path.splitext(r["file_path"])[1])

@app.route("/history")
def history():
    return redirect(url_for("reports", tab="history"))

@app.route("/analytics")
def analytics():
    return redirect(url_for("reports", tab="insights"))

# ---------------- Accounting CSV integration ----------------
@app.route("/accounting")
def accounting():
    return render_template("accounting.html")

def _csv_safe(value):
    text = "" if value is None else str(value)
    return "'" + text if text.startswith(("=", "+", "-", "@", "\t", "\r")) else text

def _csv_amount(value, row_number, field):
    amount = parse_decimal(value)
    if amount is None or amount < 0:
        raise ValueError(f"Row {row_number}: {field} must be a non-negative number.")
    return amount

def _accounting_csv_data(file_storage):
    if not file_storage or not file_storage.filename or not file_storage.filename.lower().endswith(".csv"):
        raise ValueError("Choose a CSV file.")
    try:
        content = file_storage.stream.read().decode("utf-8-sig")
    except UnicodeDecodeError as error:
        raise ValueError("CSV file must use UTF-8 encoding.") from error
    reader = csv.DictReader(io.StringIO(content))
    if not reader.fieldnames:
        raise ValueError("CSV must include a header row.")
    reader.fieldnames = [(name or "").strip().lower() for name in reader.fieldnames]
    rows = []
    try:
        for row_number, row in enumerate(reader, 2):
            if row_number > 1001:
                raise ValueError("Import is limited to 1,000 data rows per file.")
            rows.append((row_number, {(key or "").strip().lower(): (value or "").strip()
                                      for key, value in row.items() if key}))
    except csv.Error as error:
        raise ValueError(f"CSV could not be parsed: {error}") from error
    if not rows:
        raise ValueError("CSV contains no data rows.")
    return set(reader.fieldnames), rows

def _accounting_import_invoices(file_storage):
    headers, rows = _accounting_csv_data(file_storage)
    required = {"invoice_number", "vendor", "invoice_date", "subtotal", "tax", "total"}
    missing = required - headers
    if missing:
        raise ValueError("Invoice CSV is missing columns: " + ", ".join(sorted(missing)))
    imported = []
    for row_number, row in rows:
        if not any(row.values()):
            continue
        invoice_date = row.get("invoice_date", "")
        parsed_date = val.parse_date(invoice_date)
        if not row.get("invoice_number") or not row.get("vendor") or not parsed_date:
            raise ValueError(f"Row {row_number}: invoice_number, vendor, and a valid invoice_date are required.")
        due_date = row.get("due_date", "")
        if due_date and not val.parse_date(due_date):
            raise ValueError(f"Row {row_number}: due_date must be a valid date.")
        imported.append({
            "invoice_number": row["invoice_number"][:100],
            "vendor": row["vendor"][:200],
            "invoice_date": parsed_date.date().isoformat(),
            "due_date": val.parse_date(due_date).date().isoformat() if due_date else None,
            "subtotal": _csv_amount(row.get("subtotal"), row_number, "subtotal"),
            "tax": _csv_amount(row.get("tax"), row_number, "tax"),
            "total": _csv_amount(row.get("total"), row_number, "total"),
            "line_items": [],
        })
    if not imported:
        raise ValueError("CSV contains no invoice rows.")
    return imported

def _accounting_import_expenses(file_storage):
    headers, rows = _accounting_csv_data(file_storage)
    required = {"date", "merchant", "amount"}
    missing = required - headers
    if missing:
        raise ValueError("Expense CSV is missing columns: " + ", ".join(sorted(missing)))
    imported = []
    for row_number, row in rows:
        if not any(row.values()):
            continue
        merchant = row.get("merchant", "")
        date = row.get("date", "")
        if not merchant or not date:
            raise ValueError(f"Row {row_number}: merchant and date are required.")
        parsed_date = val.parse_date(date)
        if not parsed_date:
            raise ValueError(f"Row {row_number}: date must be a valid date.")
        category = row.get("category") or "Other"
        if category not in CATEGORIES:
            category = "Other"
        imported.append({
            "merchant": merchant[:200],
            "date": parsed_date.date().isoformat(),
            "amount": decimal_text(_csv_amount(row.get("amount"), row_number, "amount")),
            "category": category,
            "payment_method": row.get("payment_method", "")[:100],
        })
    if not imported:
        raise ValueError("CSV contains no expense rows.")
    return imported

@app.post("/accounting/import")
def accounting_import():
    kind = request.form.get("kind")
    try:
        if kind == "invoices":
            records = _accounting_import_invoices(request.files.get("file"))
            for record in records:
                save_invoice(None, record, source="accounting_csv")
        elif kind == "expenses":
            records = _accounting_import_expenses(request.files.get("file"))
            for record in records:
                add_expense(None, record)
        else:
            raise ValueError("Choose invoices or expenses to import.")
    except ValueError as error:
        flash(str(error))
    else:
        log_task("Accounting import", f"Imported {len(records)} {kind} from CSV")
        flash(f"Imported {len(records)} {kind}. Review imported records before relying on them.")
    return redirect(url_for("accounting"))

@app.route("/accounting/export/<kind>.csv")
def accounting_export(kind):
    output = io.StringIO()
    writer = csv.writer(output)
    if kind == "invoices":
        writer.writerow(["invoice_number", "vendor", "invoice_date", "due_date", "subtotal", "tax", "total", "status", "decision"])
        rows = q("select invoice_number,vendor,invoice_date,due_date,subtotal,tax,total,status,decision from invoices order by id")
        for row in rows:
            writer.writerow([_csv_safe(row[column]) if column in ("invoice_number", "vendor", "invoice_date", "due_date", "status", "decision")
                             else row[column] for column in row.keys()])
    elif kind == "expenses":
        writer.writerow(["date", "merchant", "category", "amount", "payment_method"])
        rows = q("select date,merchant,category,amount,payment_method from expenses order by id")
        for row in rows:
            writer.writerow([_csv_safe(row[column]) if column in ("date", "merchant", "category", "payment_method")
                             else row[column] for column in row.keys()])
    else:
        abort(404)
    return Response(
        output.getvalue(),
        mimetype="text/csv; charset=utf-8",
        headers={"Content-Disposition": f'attachment; filename="expert-desk-{kind}.csv"'},
    )

# ---------------- Settings ----------------
@app.route("/settings", methods=["GET", "POST"])
def settings():
    if request.method == "POST":
        for k in DEFAULTS:
            if k in request.form: ex("insert or replace into settings(key,value) values(?,?)", (k, request.form[k]))
        tab = request.form.get("tab", "general")
        if tab not in ("general", "ai", "appearance", "api"):
            tab = "general"
        flash("Settings saved"); return redirect(url_for("settings", tab=tab))
    tab = request.args.get("tab", "general")
    if tab not in ("general", "ai", "appearance", "api"):
        tab = "general"
    return render_template(
        "settings.html",
        tab=tab,
        api_status={
            "configured": ai.available(),
            "model": config.GEMINI_MODEL,
            "provider": "Google Gemini",
        },
    )

@app.post("/api/theme")
def api_theme():
    data = request.get_json(silent=True)
    theme = data.get("theme") if isinstance(data, dict) else None
    if theme not in ("light", "dark"):
        return jsonify(error="Theme must be 'light' or 'dark'."), 400
    ex("insert or replace into settings(key,value) values('theme',?)", (theme,))
    return jsonify(theme=theme)

@app.route("/about")
def about():
    return redirect(url_for("help"))

@app.route("/help")
def help():
    return render_template("help.html")

if __name__ == "__main__":
    app.run(debug=True, port=5000)
