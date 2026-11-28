import os
import tempfile
import unittest

import app
import config
from database import db
from services import team_service


class AuthenticatedWorkspaceTestCase(unittest.TestCase):
    def setUp(self):
        self.original_config = {
            "DB_PATH": config.DB_PATH,
            "AUTH_DB_PATH": config.AUTH_DB_PATH,
            "UPLOAD_DIR": config.UPLOAD_DIR,
            "REPORT_DIR": config.REPORT_DIR,
        }
        self.original_testing = app.app.config["TESTING"]
        self.temp_dir = tempfile.TemporaryDirectory()
        config.DB_PATH = os.path.join(self.temp_dir.name, "workspace.sqlite3")
        config.AUTH_DB_PATH = os.path.join(self.temp_dir.name, "auth.sqlite3")
        config.UPLOAD_DIR = os.path.join(self.temp_dir.name, "uploads")
        config.REPORT_DIR = os.path.join(self.temp_dir.name, "reports")
        os.makedirs(config.UPLOAD_DIR)
        os.makedirs(config.REPORT_DIR)
        app.app.config["TESTING"] = True
        db.init_db()
        team_service.initialize(config.AUTH_DB_PATH)
        self.client = app.app.test_client()
        response = self.client.post("/setup", data={
            "business_name": "Test Business",
            "username": "test-owner",
            "password": "Secure-test-password-123",
        })
        if response.status_code != 302:
            raise AssertionError(f"Could not create test workspace: HTTP {response.status_code}")

    def tearDown(self):
        config.DB_PATH = self.original_config["DB_PATH"]
        config.AUTH_DB_PATH = self.original_config["AUTH_DB_PATH"]
        config.UPLOAD_DIR = self.original_config["UPLOAD_DIR"]
        config.REPORT_DIR = self.original_config["REPORT_DIR"]
        app.app.config["TESTING"] = self.original_testing
        self.temp_dir.cleanup()
