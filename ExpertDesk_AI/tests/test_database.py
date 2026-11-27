import os
import sqlite3
import tempfile
import unittest

import config
from database import db


class VerifiedAtMigrationTests(unittest.TestCase):
    def setUp(self):
        self.original_db_path = config.DB_PATH
        self.temp_dir = tempfile.TemporaryDirectory()
        config.DB_PATH = os.path.join(self.temp_dir.name, "legacy.db")
        connection = sqlite3.connect(config.DB_PATH)
        connection.execute("""create table invoices(
            id integer primary key, document_id integer, invoice_number text, vendor text,
            invoice_date text, due_date text, subtotal real, tax real, total real,
            line_items text, status text, decision text default 'pending', checks text,
            explanation text, source text, created_at text
        )""")
        connection.execute(
            "insert into invoices(invoice_number,status,created_at) values(?,?,?)",
            ("INV-001", "Verified", "2026-11-26 10:00"),
        )
        connection.commit()
        connection.close()

    def tearDown(self):
        config.DB_PATH = self.original_db_path
        self.temp_dir.cleanup()

    def test_adds_verified_at_and_backfills_existing_verified_invoices(self):
        db.init_db()
        db.init_db()

        invoice = db.q("select verified_at from invoices where invoice_number=?", ("INV-001",), one=True)
        self.assertEqual(invoice["verified_at"], "2026-11-26 10:00")

    def test_creates_escalation_queue_table(self):
        db.init_db()
        table = db.q("select name from sqlite_master where type='table' and name='invoice_escalations'", one=True)
        self.assertIsNotNone(table)


if __name__ == "__main__":
    unittest.main()
