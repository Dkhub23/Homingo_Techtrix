import os, json, uuid, datetime as dt, csv, io
from collections import Counter
from flask import Flask, Response, render_template, request, redirect, url_for, flash, jsonify, send_file, abort
from werkzeug.utils import secure_filename
import config
from database.db import q, ex, init_db, delete_chat_session as delete_chat_session_record
from services import pdf_processor, document_classifier, gemini_service as ai, invoice_validator as val, report_service as rep, escalation_service

app = Flask(__name__)
app.config.update(SECRET_KEY=config.SECRET_KEY, MAX_CONTENT_LENGTH=config.MAX_MB * 1024 * 1024)
for d in (config.UPLOAD_DIR, config.REPORT_DIR):
    os.makedirs(d, exist_ok=True)
init_db()

DEFAULTS = dict(business_name="My Business", currency="₹", language="English", detail="simple", theme="light", date_format="%d %b %Y")
CATEGORIES = ["Travel", "Food", "Office supplies", "Transport", "Software", "Other"]
now = lambda: dt.datetime.now().strftime("%Y-%m-%d %H:%M")

def setting(k):
    r = q("select value from settings where key=?", (k,), one=True)
    return r["value"] if r else DEFAULTS[k]

@app.context_processor
def inject():
    return dict(S={k: setting(k) for k in DEFAULTS}, today=dt.date.today().strftime("%d %b %Y"), ai_on=ai.available())

@app.template_filter("money")
def money(v):
    return "-" if v is None else f"{setting('currency')}{float(v):,.2f}"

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

def log_task(kind, title, doc_id=None, ref=None, status="Completed", result=""):
    return ex("insert into ai_tasks(task_type,title,document_id,ref_id,status,result,created_at) values(?,?,?,?,?,?,?)",
              (kind, title, doc_id, ref, status, result, now()))

def process_upload(f):
    name = secure_filename(f.filename or "")
    ext = name.rsplit(".", 1)[-1].lower() if "." in name else ""
    if ext not in config.ALLOWED:
        raise ValueError(f"Unsupported file type: {name or 'unnamed'}")
    stored = f"{uuid.uuid4().hex}.{ext}"
    path = os.path.join(config.UPLOAD_DIR, stored)
    f.save(path)
    text, pages = pdf_processor.extract(path, ext)
    status = "Processed" if text else "Needs OCR"
    return ex("insert into documents(filename,stored_name,ext,doc_type,status,pages,text,uploaded_at) values(?,?,?,?,?,?,?,?)",
              (name, stored, ext, document_classifier.classify(text), status, pages, text, now()))

def save_invoice(doc_id, data, source="ai", inv_id=None):
    others = [r["invoice_number"] for r in q("select invoice_number from invoices where id!=?", (inv_id or -1,))]
    checks, status = val.validate(data, others)
    expl = ai.explain_invoice(data, checks, setting("language"), setting("detail"))
    vals = (data.get("invoice_number"), data.get("vendor"), data.get("invoice_date"), data.get("due_date"), data.get("subtotal"),
            data.get("tax"), data.get("total"), json.dumps(data.get("line_items") or []), status, json.dumps(checks), expl)
    if inv_id:
        ex("update invoices set invoice_number=?,vendor=?,invoice_date=?,due_date=?,subtotal=?,tax=?,total=?,line_items=?,status=?,checks=?,explanation=?,verified_at=?,decision='pending' where id=?",
           vals + (now() if status == "Verified" else None, inv_id))
        return inv_id
    new = ex("insert into invoices(invoice_number,vendor,invoice_date,due_date,subtotal,tax,total,line_items,status,checks,explanation,document_id,source,created_at,verified_at) values(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
             vals + (doc_id, source, now(), now() if status == "Verified" else None))
    log_task("Invoice", f"Invoice verification {data.get('invoice_number') or ''}".strip(), doc_id, new, "Completed" if status == "Verified" else "Review", expl)
    return new

def run_invoice(doc_id):
    doc = q("select * from documents where id=?", (doc_id,), one=True)
    if not doc: abort(404)
    return save_invoice(doc_id, ai.extract_invoice(doc["text"] or ""))

def add_report(title, kind, related, path, summary, status="Ready"):
    rid = ex("insert into reports(title,kind,related_id,file_path,summary,status,created_at) values(?,?,?,?,?,?,?)", (title, kind, related, path, summary, status, now()))
    log_task("Report", title, None, rid, "Completed", summary)
    return rid

def business_invoice_context():
    rows = q("""select invoice_number,vendor,invoice_date,due_date,total,status,decision,checks,created_at
                from invoices order by id desc limit 100""")
    records = []
    for row in rows:
        failures = val.failed_checks(fromjson(row["checks"]))
        records.append(dict(invoice_number=row["invoice_number"], vendor=row["vendor"], invoice_date=row["invoice_date"],
                            due_date=row["due_date"], total=row["total"], status=row["status"], decision=row["decision"],
                            failed_checks=[check["name"] for check in failures], created_at=row["created_at"]))
    return f"Today: {dt.date.today().isoformat()}\nStored invoice records (newest first; up to 100):\n" + \
        json.dumps(records, ensure_ascii=False)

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
    hist = [dict(r) for r in q(
        "select role,content from messages where session_id=? order by id desc limit 8",
        (session_id,),
    )][::-1]
    message_time = now()
    user_count = q(
        "select count(*) as count from messages where session_id=? and role='user'",
        (session_id,),
        one=True,
    )["count"]
    ex(
        "insert into messages(role,content,created_at,session_id) values('user',?,?,?)",
        (msg, message_time, session_id),
    )
    if not user_count:
        title = " ".join(msg.split())[:48]
        ex("update chat_sessions set title=?,updated_at=? where id=?", (title, message_time, session_id))
    context = business_invoice_context()
    if doc:
        context += "\n\nSelected document:\n" + (doc["text"] or "")
    reply = ai.chat(hist, msg, context, setting("language")) or \
        "Gemini is not configured yet. Add GEMINI_API_KEY to .env to enable business-data questions."
    task_id = log_task("Chat", msg[:60], int(doc_id) if doc_id else None, None, "Completed", reply)
    reply_time = now()
    ex(
        "insert into messages(role,content,created_at,session_id) values('assistant',?,?,?)",
        (reply, reply_time, session_id),
    )
    ex("update chat_sessions set updated_at=? where id=?", (reply_time, session_id))
    return jsonify(reply=reply, task_id=task_id, session_id=session_id)

# ---------------- Documents ----------------
@app.route("/documents")
def documents():
    return redirect(url_for("invoices", tab="files", q=request.args.get("q", "")))

@app.post("/documents/upload")
def documents_upload():
    for f in request.files.getlist("files"):
        try: process_upload(f); flash(f"Uploaded {f.filename}")
        except ValueError as e: flash(str(e))
    return redirect(url_for("documents"))

@app.route("/documents/<int:did>")
def document_detail(did):
    return redirect(url_for("invoices", tab="files", doc=did))

@app.route("/documents/<int:did>/file")
def document_file(did):
    doc = q("select * from documents where id=?", (did,), one=True) or abort(404)
    return send_file(os.path.join(config.UPLOAD_DIR, doc["stored_name"]), download_name=doc["filename"], as_attachment=bool(request.args.get("dl")))

@app.post("/documents/<int:did>/rename")
def document_rename(did):
    n = secure_filename(request.form.get("name", ""))
    if n: ex("update documents set filename=? where id=?", (n, did))
    return redirect(url_for("document_detail", did=did))

@app.post("/documents/<int:did>/delete")
def document_delete(did):
    doc = q("select * from documents where id=?", (did,), one=True) or abort(404)
    try: os.remove(os.path.join(config.UPLOAD_DIR, doc["stored_name"]))
    except OSError: pass
    for t in ("invoice_escalations", "invoices", "expenses", "ai_tasks"): ex(f"delete from {t} where document_id=?", (did,))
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

    file_sql, file_args = "select * from documents", []
    if search:
        file_sql += " where filename like ?"
        file_args.append(f"%{search}%")
    files = q(file_sql + " order by id desc", file_args)
    selected_file = None
    selected_tasks = []
    selected_id = request.args.get("doc", type=int)
    if selected_id:
        selected_file = q("select * from documents where id=?", (selected_id,), one=True) or abort(404)
        selected_tasks = q("select * from ai_tasks where document_id=? order by id desc", (selected_id,))
    escalations = q("""select e.id,e.invoice_id,e.status,e.created_at,i.invoice_number
                       from invoice_escalations e left join invoices i on i.id=e.invoice_id
                       where e.status='Pending handoff' order by e.id desc""")
    return render_template("invoices.html", stats=stats, rows=rows, files=files, selected_file=selected_file,
                           selected_tasks=selected_tasks, tab=tab, invoice_filter=invoice_filter, search=search,
                           escalations=escalations)

@app.route("/invoices/add", methods=["GET", "POST"])
@app.route("/check-invoice", methods=["GET", "POST"])
def invoice_add():
    if request.method == "GET":
        return render_template("invoice_add.html", docs=q("select id,filename from documents where doc_type in ('Invoice','Other','Receipt') order by id desc"),
                               selected_doc=request.args.get("doc"))
    mode = request.form.get("mode")
    try:
        if mode == "upload":
            iid = run_invoice(process_upload(request.files["file"]))
        elif mode == "existing":
            iid = run_invoice(int(request.form["doc_id"]))
        else:
            g = request.form.get
            n = lambda k: ai.num(g(k))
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
        line_items = []
        for description, quantity, amount in zip(
            request.form.getlist("line_description"),
            request.form.getlist("line_quantity"),
            request.form.getlist("line_amount"),
        ):
            if description.strip() or quantity.strip() or amount.strip():
                line_items.append(dict(description=description.strip(), quantity=ai.num(quantity), amount=ai.num(amount)))
        data = dict(invoice_number=g("invoice_number"), vendor=g("vendor"), invoice_date=g("invoice_date"), due_date=g("due_date"),
                    subtotal=ai.num(g("subtotal")), tax=ai.num(g("tax")), total=ai.num(g("total")), line_items=line_items)
        save_invoice(inv["document_id"], data, inv_id=iid)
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
        else:
            flash("Invoice saved and verification checks re-run.")
        return redirect(url_for("invoice_detail", iid=iid))
    checks = fromjson(inv["checks"])
    return render_template("invoice_detail.html", i=inv, checks=checks, line_items=fromjson(inv["line_items"]),
                           can_approve=val.can_approve(checks),
                           escalations=q("select id,status,created_at from invoice_escalations where invoice_id=? order by id desc", (iid,)),
                           doc=q("select * from documents where id=?", (inv["document_id"],), one=True) if inv["document_id"] else None)

@app.post("/invoices/<int:iid>/report")
def invoice_report(iid):
    inv = q("select * from invoices where id=?", (iid,), one=True) or abort(404)
    path = rep.invoice_report(dict(inv), fromjson(inv["checks"]), setting("currency"))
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
    return render_template("expenses.html", rows=rows, stats=stats, categories=CATEGORIES)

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
    path = rep.expense_report(rows, s, e, fmt, setting("currency"))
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
    return render_template(
        "ask.html",
        docs=docs,
        sel=document_id,
        msgs=q("select * from messages where session_id=? order by id desc limit 20", (session_id,))[::-1],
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
    res = ai.doc_action(doc["text"] or "", action, d.get("question", ""), setting("language"))
    tid = log_task("Document analysis", f"{action.title()} - {doc['filename']}", doc["id"], None, "Completed", res)
    return jsonify(result=res, task_id=tid, legal=doc["doc_type"] in ("Agreement", "Policy"))

@app.post("/api/assistant/report/<int:tid>")
def assistant_report(tid):
    t = q("select * from ai_tasks where id=?", (tid,), one=True) or abort(404)
    doc = q("select filename from documents where id=?", (t["document_id"],), one=True)
    path = rep.analysis_report(t["title"], doc["filename"] if doc else "-", t["title"], t["result"] or "")
    rid = add_report(t["title"], "Document analysis", tid, path, (t["result"] or "")[:200])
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
    insights = {
        "Invoices by status": sorted(invoice_status.items()),
        "Most common failed checks": sorted(failed_counts.items(), key=lambda item: (-item[1], item[0]))[:8],
        "Activity over time": sorted(activity_by_day.items()),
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

# ---------------- Settings ----------------
@app.route("/settings", methods=["GET", "POST"])
def settings():
    if request.method == "POST":
        for k in DEFAULTS:
            if k in request.form: ex("insert or replace into settings(key,value) values(?,?)", (k, request.form[k]))
        flash("Settings saved"); return redirect(url_for("settings"))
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
