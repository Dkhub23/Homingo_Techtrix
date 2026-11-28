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
    message_columns = {row["name"] for row in c.execute("pragma table_info(messages)")}
    if "session_id" not in message_columns:
        c.execute("alter table messages add column session_id integer")
    orphaned_count = c.execute("select count(*) from messages where session_id is null").fetchone()[0]
    if orphaned_count:
        first_message = c.execute(
            "select content from messages where session_id is null and role='user' order by id limit 1"
        ).fetchone()
        title = " ".join((first_message["content"] if first_message else "").split())[:48] or "Previous conversation"
        created_at = c.execute("select min(created_at) from messages where session_id is null").fetchone()[0]
        updated_at = c.execute("select max(created_at) from messages where session_id is null").fetchone()[0]
        cursor = c.execute(
            "insert into chat_sessions(title,created_at,updated_at) values(?,?,?)",
            (title, created_at, updated_at),
        )
        c.execute("update messages set session_id=? where session_id is null", (cursor.lastrowid,))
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

def delete_chat_session(session_id):
    c = _conn()
    try:
        with c:
            if not c.execute("select 1 from chat_sessions where id=?", (session_id,)).fetchone():
                return False
            c.execute("delete from messages where session_id=?", (session_id,))
            return c.execute("delete from chat_sessions where id=?", (session_id,)).rowcount > 0
    finally:
        c.close()
