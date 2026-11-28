"""Provision isolated SQLite and file storage for each business."""

import os
import uuid

import config
from database import db


def create_workspace(defaults):
    workspace_id = uuid.uuid4().hex
    workspace_root = os.path.join(config.BASE, "database", "businesses")
    storage_root = os.path.join(config.BASE, "instance", "businesses", workspace_id)
    db_path = os.path.join(workspace_root, f"{workspace_id}.sqlite3")
    upload_path = os.path.join(storage_root, "uploads")
    report_path = os.path.join(storage_root, "reports")
    os.makedirs(upload_path, exist_ok=True)
    os.makedirs(report_path, exist_ok=True)
    with db.using_database(db_path):
        db.init_db()
        for key, value in defaults.items():
            db.ex("insert or replace into settings(key,value) values(?,?)", (key, value))
    return db_path, upload_path, report_path
