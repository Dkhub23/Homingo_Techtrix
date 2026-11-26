import os, json, uuid, datetime as dt
from flask import Flask, render_template, request, redirect, url_for, flash, jsonify, send_file, abort
from werkzeug.utils import secure_filename
import config
from database.db import q, ex, init_db
from services import pdf_processor, document_classifier, gemini_service as ai, invoice_validator as val, report_service as rep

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
            "Failed": "bad", "rejected": "bad"}.get(s, "")

@app.template_filter("fromjson")
def fromjson(s):
    try: return json.loads(s or "[]")
    except Exception: return []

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
        ex("update invoices set invoice_number=?,vendor=?,invoice_date=?,due_date=?,subtotal=?,tax=?,total=?,line_items=?,status=?,checks=?,explanation=? where id=?", vals + (inv_id,))
        return inv_id
    new = ex("insert into invoices(invoice_number,vendor,invoice_date,due_date,subtotal,tax,total,line_items,status,checks,explanation,document_id,source,created_at) values(?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
             vals + (doc_id, source, now()))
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

# ---------------- Dashboard ----------------
@app.route("/")
def dashboard():
    c = lambda s: q(s, one=True)["c"]
    stats = dict(docs=c("select count(*) c from documents"), inv=c("select count(*) c from invoices"),
                 tasks=c("select count(*) c from ai_tasks where status='Completed'"),
                 review=c("select count(*) c from invoices where status='Review' and decision='pending'"))
    recent = q("select t.*, d.filename from ai_tasks t left join documents d on d.id=t.document_id order by t.id desc limit 8")
    insights = []
    if stats["review"]: insights.append(f"{stats['review']} invoice(s) are waiting for your review.")
    n = c("select count(*) c from invoices where checks like '%\"fail\"%'")
    if n: insights.append(f"{n} invoice(s) have failed at least one validation check.")
    n = c("select count(*) c from documents where status='Needs OCR'")
    if n: insights.append(f"{n} document(s) have no readable text (install Tesseract OCR or upload a clearer file).")
    return render_template("dashboard.html", stats=stats, recent=recent, insights=insights)

# ---------------- Workspace (chat) ----------------
@app.route("/workspace")
def workspace():
    return render_template("workspace.html", docs=q("select id,filename from documents order by id desc"), msgs=q("select * from messages order by id desc limit 20")[::-1])

@app.post("/api/chat")
def api_chat():
    d = request.get_json(force=True)
    msg, doc_id = (d.get("message") or "").strip(), d.get("doc_id")
    if not msg: return jsonify(reply="Please type a request.")
    hist = [dict(r) for r in q("select role,content from messages order by id desc limit 8")][::-1]
    ex("insert into messages(role,content,created_at) values('user',?,?)", (msg, now()))
    low, card = msg.lower(), None
    if doc_id and any(w in low for w in ("invoice", "total", "bill", "error", "verify", "check")):
        inv_id = run_invoice(int(doc_id))
        inv = q("select * from invoices where id=?", (inv_id,), one=True)
        calc = round((inv["subtotal"] or 0) + (inv["tax"] or 0), 2) if inv["subtotal"] is not None else None
        card = dict(status=inv["status"], total=money(inv["total"]), calc=money(calc), diff=money(abs((inv["total"] or 0) - calc)) if calc is not None and inv["total"] is not None else "-", link=url_for("invoice_detail", iid=inv_id))
        reply = inv["explanation"]
    else:
        doc = q("select text from documents where id=?", (doc_id,), one=True) if doc_id else None
        reply = ai.chat(hist, msg, doc["text"] if doc else "", setting("language")) or \
            "Gemini is not configured yet. Add GEMINI_API_KEY to .env for general answers. You can still select an invoice and ask me to 'check this invoice'."
        log_task("Chat", msg[:60], int(doc_id) if doc_id else None, None, "Completed", reply)
    ex("insert into messages(role,content,created_at) values('assistant',?,?)", (reply, now()))
    return jsonify(reply=reply, card=card)

# ---------------- Documents ----------------
@app.route("/documents")
def documents():
    sql, a = "select * from documents where 1=1", []
    for col, key in (("doc_type", "type"), ("status", "status")):
        if request.args.get(key): sql += f" and {col}=?"; a.append(request.args[key])
    if request.args.get("q"): sql += " and filename like ?"; a.append(f"%{request.args['q']}%")
    return render_template("documents.html", docs=q(sql + " order by id desc", a))

@app.post("/documents/upload")
def documents_upload():
    for f in request.files.getlist("files"):
        try: process_upload(f); flash(f"Uploaded {f.filename}")
        except ValueError as e: flash(str(e))
    return redirect(url_for("documents"))

@app.route("/documents/<int:did>")
def document_detail(did):
    doc = q("select * from documents where id=?", (did,), one=True) or abort(404)
    return render_template("document_detail.html", d=doc, tasks=q("select * from ai_tasks where document_id=? order by id desc", (did,)))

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
    for t in ("invoices", "expenses", "ai_tasks"): ex(f"delete from {t} where document_id=?", (did,))
    ex("delete from documents where id=?", (did,))
    flash("Document and associated data deleted"); return redirect(url_for("documents"))

# ---------------- Invoices ----------------
@app.route("/invoices")
def invoices():
    c = lambda s: q(s, one=True)["c"]
    stats = dict(total=c("select count(*) c from invoices"), verified=c("select count(*) c from invoices where status='Verified'"),
                 review=c("select count(*) c from invoices where status='Review'"),
                 dups=c("select count(*) c from invoices where checks like '%Invoice number already exists%'"))
    return render_template("invoices.html", stats=stats, rows=q("select * from invoices order by id desc"))

@app.route("/invoices/add", methods=["GET", "POST"])
def invoice_add():
    if request.method == "GET":
        return render_template("invoice_add.html", docs=q("select id,filename from documents where doc_type in ('Invoice','Other','Receipt') order by id desc"))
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
        data = dict(invoice_number=g("invoice_number"), vendor=g("vendor"), invoice_date=g("invoice_date"), due_date=g("due_date"),
                    subtotal=ai.num(g("subtotal")), tax=ai.num(g("tax")), total=ai.num(g("total")), line_items=fromjson(inv["line_items"]))
        save_invoice(inv["document_id"], data, inv_id=iid)
        if act in ("approve", "reject"):
            ex("update invoices set decision=? where id=?", ("approved" if act == "approve" else "rejected", iid))
            log_task("Invoice", f"Invoice {data['invoice_number']} {act}d by user", inv["document_id"], iid)
        flash("Invoice updated and re-verified")
        return redirect(url_for("invoice_detail", iid=iid))
    return render_template("invoice_detail.html", i=inv, checks=fromjson(inv["checks"]),
                           doc=q("select * from documents where id=?", (inv["document_id"],), one=True) if inv["document_id"] else None)

@app.post("/invoices/<int:iid>/report")
def invoice_report(iid):
    inv = q("select * from invoices where id=?", (iid,), one=True) or abort(404)
    path = rep.invoice_report(dict(inv), fromjson(inv["checks"]), setting("currency"))
    rid = add_report(f"Invoice verification - {inv['invoice_number']}", "Invoice", iid, path, f"Status: {inv['status']}; decision: {inv['decision']}")
    return redirect(url_for("report_download", rid=rid))

# ---------------- Expenses ----------------
@app.route("/expenses")
def expenses():
    rows = q("select * from expenses order by id desc")
    total = sum(r["amount"] or 0 for r in rows)
    bycat = {}
    for r in rows: bycat[r["category"]] = bycat.get(r["category"], 0) + (r["amount"] or 0)
    month = dt.date.today().strftime("%Y-%m")
    monthly = sum(r["amount"] or 0 for r in rows if (r["date"] or r["created_at"] or "").startswith(month) or (r["created_at"] or "").startswith(month))
    top = max(bycat, key=bycat.get) if bycat else "-"
    return render_template("expenses.html", rows=rows, total=total, monthly=monthly, top=top, bycat=bycat, cats=CATEGORIES)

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
@app.route("/assistant")
def assistant():
    return render_template("assistant.html", docs=q("select id,filename,doc_type from documents order by id desc"), sel=request.args.get("doc"))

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
@app.route("/reports")
def reports():
    return render_template("reports.html", rows=q("select * from reports order by id desc"))

@app.route("/reports/<int:rid>/download")
def report_download(rid):
    r = q("select * from reports where id=?", (rid,), one=True) or abort(404)
    return send_file(r["file_path"], as_attachment=True, download_name=os.path.basename(r["title"]).replace(" ", "_") + os.path.splitext(r["file_path"])[1])

@app.route("/history")
def history():
    f = request.args.get("type")
    rows = q("select t.*, d.filename from ai_tasks t left join documents d on d.id=t.document_id" + (" where t.task_type=?" if f else "") + " order by t.id desc", (f,) if f else ())
    return render_template("history.html", rows=rows, f=f)

@app.route("/analytics")
def analytics():
    c = lambda s: q(s, one=True)["c"]
    kpi = dict(docs=c("select count(*) c from documents"), inv=c("select count(*) c from invoices"),
               disc=c("select count(*) c from invoices where checks like '%\"fail\"%'"), pending=c("select count(*) c from invoices where decision='pending' and status='Review'"))
    mk = lambda sql: [(r[0] or "-", r[1]) for r in q(sql)]
    charts = {"Documents by month": mk("select substr(uploaded_at,1,7), count(*) from documents group by 1 order by 1"),
              "Invoice status": mk("select status, count(*) from invoices group by 1"),
              "Expense categories": mk("select category, round(sum(amount),2) from expenses group by 1"),
              "Task types": mk("select task_type, count(*) from ai_tasks group by 1")}
    return render_template("analytics.html", kpi=kpi, charts=charts)

# ---------------- Settings / About ----------------
@app.route("/settings", methods=["GET", "POST"])
def settings():
    if request.method == "POST":
        for k in DEFAULTS:
            if k in request.form: ex("insert or replace into settings(key,value) values(?,?)", (k, request.form[k]))
        flash("Settings saved"); return redirect(url_for("settings"))
    return render_template("settings.html", model=config.GEMINI_MODEL)

@app.route("/about")
def about():
    return render_template("about.html")

if __name__ == "__main__":
    app.run(debug=True, port=5000)
