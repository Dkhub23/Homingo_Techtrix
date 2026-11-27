import sqlite3, os
import config

def _conn():
    c = sqlite3.connect(config.DB_PATH)
    c.row_factory = sqlite3.Row
    return c

def init_db():
    c = _conn()
    with open(os.path.join(config.BASE, "database", "schema.sql")) as f:
        c.executescript(f.read())
    invoice_columns = {row["name"] for row in c.execute("pragma table_info(invoices)")}
    if "verified_at" not in invoice_columns:
        c.execute("alter table invoices add column verified_at text")
        c.execute("update invoices set verified_at=created_at where status='Verified' and verified_at is null")
    c.commit()
    c.close()

def q(sql, args=(), one=False):
    c = _conn()
    try:
        rows = c.execute(sql, args).fetchall()
        return (rows[0] if rows else None) if one else rows
    finally:
        c.close()

def ex(sql, args=()):
    c = _conn()
    try:
        cur = c.execute(sql, args)
        c.commit()
        return cur.lastrowid
    finally:
        c.close()
