import os, uuid
from html.parser import HTMLParser
from xml.sax.saxutils import escape
from reportlab.lib.pagesizes import A4
from reportlab.lib import colors
from reportlab.lib.styles import getSampleStyleSheet
from reportlab.platypus import (
    ListFlowable, ListItem, Paragraph, Preformatted, SimpleDocTemplate, Spacer,
    Table, TableStyle,
)
import config
from services.chat_formatting import render_markdown

ST = getSampleStyleSheet()
def _t(s):  # core PDF fonts lack the rupee glyph
    return str(s if s is not None else "-").replace("₹", "Rs.")

def _table(rows, widths=None):
    t = Table([[Paragraph(_t(c), ST["BodyText"]) for c in r] for r in rows], colWidths=widths, repeatRows=1)
    t.setStyle(TableStyle([("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#0f1b3d")), ("TEXTCOLOR", (0, 0), (-1, 0), colors.white),
                           ("GRID", (0, 0), (-1, -1), .4, colors.lightgrey), ("VALIGN", (0, 0), (-1, -1), "TOP")]))
    for i in range(len(rows[0]) if rows else 0):
        pass
    return t

def _pdf(title, blocks, output_dir=None):
    output_dir = output_dir or config.REPORT_DIR
    os.makedirs(output_dir, exist_ok=True)
    path = os.path.join(output_dir, f"{uuid.uuid4().hex[:10]}.pdf")
    doc = SimpleDocTemplate(path, pagesize=A4, title=title)
    doc.build([Paragraph(escape(_t(title)), ST["Title"])] + blocks)
    return path

def _h(s): return Paragraph(f"<b>{_t(s)}</b>", ST["Heading3"])
def _p(s): return Paragraph(_t(s).replace("\n", "<br/>"), ST["BodyText"])

def invoice_report(inv, checks, cur="₹", output_dir=None):
    f = lambda v: "-" if v is None else f"{cur}{v:,.2f}"
    rows = [["Field", "Value"], ["Invoice number", inv["invoice_number"]], ["Vendor", inv["vendor"]], ["Invoice date", inv["invoice_date"]],
            ["Due date", inv["due_date"]], ["Subtotal", f(inv["subtotal"])], ["Tax", f(inv["tax"])], ["Total", f(inv["total"])]]
    crow = [["Check", "Result", "Detail"]] + [[c["name"], c["status"].upper(), c["message"]] for c in checks]
    issues = [c for c in checks if c["status"] != "ok"]
    nxt = "Compare flagged fields against the original document, correct them, then approve." if issues else "No issues detected. Approve after a final visual check."
    return _pdf(f"Invoice Verification Report - {inv['invoice_number'] or 'N/A'}", [
        _h("Review status"), _p(f"{inv['status']} | Decision: {inv['decision']}"), Spacer(1, 8), _h("Extracted information"),
        _table(rows, [150, 330]), Spacer(1, 8), _h("Verification checks"), _table(crow, [130, 60, 290]), Spacer(1, 8),
        _h("AI explanation"), _p(inv["explanation"] or "-"), _h("Suggested next steps"), _p(nxt),
        Spacer(1, 12), _p("Assistance tool only - not a legal or tax compliance certification.")], output_dir)

def expense_report(rows, start, end, fmt, cur="₹", output_dir=None):
    total = sum(r["amount"] or 0 for r in rows)
    cat = {}
    for r in rows:
        cat[r["category"]] = cat.get(r["category"], 0) + (r["amount"] or 0)
    if fmt == "xlsx":
        from openpyxl import Workbook
        wb = Workbook(); ws = wb.active; ws.title = "Expenses"
        ws.append(["Date", "Merchant", "Category", "Amount", "Payment"])
        for r in rows: ws.append([r["date"], r["merchant"], r["category"], r["amount"], r["payment_method"]])
        ws.append([]); ws.append(["", "", "TOTAL", total])
        s2 = wb.create_sheet("By category"); s2.append(["Category", "Amount"])
        for k, v in cat.items(): s2.append([k, v])
        output_dir = output_dir or config.REPORT_DIR
        os.makedirs(output_dir, exist_ok=True)
        path = os.path.join(output_dir, f"{uuid.uuid4().hex[:10]}.xlsx"); wb.save(path); return path
    return _pdf(f"Expense Report ({start} to {end})", [
        _p(f"Total expenses: {cur}{total:,.2f} across {len(rows)} transactions"), _h("Category breakdown"),
        _table([["Category", "Amount"]] + [[k, f"{cur}{v:,.2f}"] for k, v in cat.items()], [250, 150]), Spacer(1, 8),
        _h("Transactions"), _table([["Date", "Merchant", "Category", "Amount"]] + [[r["date"], r["merchant"], r["category"], f"{cur}{(r['amount'] or 0):,.2f}"] for r in rows], [80, 170, 120, 90])], output_dir)

def analysis_report(title, doc_name, action, result, output_dir=None):
    return _pdf(title, [_p(f"Document: {doc_name}"), _p(f"Analysis type: {action}"), _h("Result"), _p(result),
                        Spacer(1, 12), _p("Informational only. Does not replace a qualified legal or financial professional.")], output_dir)


class _MarkdownTree(HTMLParser):
    VOID_TAGS = {"br", "hr"}

    def __init__(self, source):
        super().__init__(convert_charrefs=True)
        self.root = {"tag": "root", "children": []}
        self.stack = [self.root]
        self.feed(source)

    def handle_starttag(self, tag, attrs):
        node = {"tag": tag, "attrs": dict(attrs), "children": []}
        self.stack[-1]["children"].append(node)
        if tag not in self.VOID_TAGS:
            self.stack.append(node)

    def handle_startendtag(self, tag, attrs):
        self.handle_starttag(tag, attrs)

    def handle_endtag(self, tag):
        for index in range(len(self.stack) - 1, 0, -1):
            if self.stack[index]["tag"] == tag:
                del self.stack[index:]
                return

    def handle_data(self, data):
        self.stack[-1]["children"].append(data)


def _inline_markdown(node):
    if isinstance(node, str):
        return escape(node)
    tag = node["tag"]
    content = "".join(_inline_markdown(child) for child in node["children"])
    if tag in ("b", "strong"):
        return f"<b>{content}</b>"
    if tag in ("i", "em"):
        return f"<i>{content}</i>"
    if tag == "code":
        return f'<font name="Courier">{content}</font>'
    if tag == "br":
        return "<br/>"
    return content


def _plain_markdown(node):
    if isinstance(node, str):
        return node
    return "".join(_plain_markdown(child) for child in node["children"])


def _markdown_blocks(nodes, available_width):
    blocks = []
    for node in nodes:
        if isinstance(node, str):
            if node.strip():
                blocks.append(Paragraph(escape(node), ST["BodyText"]))
            continue
        tag = node["tag"]
        if tag == "p" or tag in ("h1", "h2", "h3", "h4", "h5", "h6", "blockquote"):
            style = ST["BodyText"] if tag in ("p", "blockquote") else ST[f"Heading{min(int(tag[1]), 3)}"]
            content = _inline_markdown(node)
            if tag.startswith("h"):
                content = f"<b>{content}</b>"
            blocks.append(Paragraph(content, style))
        elif tag in ("ul", "ol"):
            items = [
                ListItem(Paragraph(_inline_markdown(item), ST["BodyText"]))
                for item in node["children"]
                if not isinstance(item, str) and item["tag"] == "li"
            ]
            if items:
                blocks.append(ListFlowable(items, bulletType="1" if tag == "ol" else "bullet"))
        elif tag == "pre":
            blocks.append(Preformatted(_plain_markdown(node), ST["Code"]))
        elif tag == "table":
            rows = []
            for row in _table_rows(node):
                cells = [
                    Paragraph(_inline_markdown(cell), ST["BodyText"])
                    for cell in row
                ]
                if cells:
                    rows.append(cells)
            if rows:
                columns = max(len(row) for row in rows)
                rows = [row + [Paragraph("", ST["BodyText"])] * (columns - len(row)) for row in rows]
                table = Table(
                    rows,
                    colWidths=[available_width / columns] * columns,
                    repeatRows=1,
                )
                table.setStyle(TableStyle([
                    ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#E8ECF5")),
                    ("GRID", (0, 0), (-1, -1), .4, colors.lightgrey),
                    ("VALIGN", (0, 0), (-1, -1), "TOP"),
                ]))
                blocks.append(table)
        elif tag == "hr":
            blocks.append(Spacer(1, 8))
        else:
            blocks.extend(_markdown_blocks(node["children"], available_width))
        if tag in ("p", "h1", "h2", "h3", "h4", "h5", "h6", "blockquote", "ul", "ol", "table", "pre"):
            blocks.append(Spacer(1, 6))
    return blocks


def _table_rows(node):
    if node["tag"] == "tr":
        return [[child for child in node["children"] if not isinstance(child, str) and child["tag"] in ("th", "td")]]
    rows = []
    for child in node["children"]:
        if not isinstance(child, str):
            rows.extend(_table_rows(child))
    return rows


def chat_report(title, result, output_dir=None):
    """Create a clean PDF from an assistant answer without interpreting raw HTML."""
    safe_html = str(render_markdown(result))
    output_dir = output_dir or config.REPORT_DIR
    os.makedirs(output_dir, exist_ok=True)
    doc = SimpleDocTemplate(
        os.path.join(output_dir, f"{uuid.uuid4().hex[:10]}.pdf"),
        pagesize=A4,
        title=title,
    )
    blocks = _markdown_blocks(_MarkdownTree(safe_html).root["children"], doc.width)
    doc.build([Paragraph(escape(_t(title)), ST["Title"])] + blocks)
    return doc.filename
