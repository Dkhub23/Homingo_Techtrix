import os
import secrets
from dotenv import load_dotenv
load_dotenv()
BASE = os.path.dirname(os.path.abspath(__file__))
SECRET_KEY = os.getenv("SECRET_KEY") or secrets.token_hex(32)
GEMINI_API_KEY = os.getenv("GEMINI_API_KEY", "")   # server-side only, never sent to the browser
GEMINI_MODEL = os.getenv("GEMINI_MODEL", "gemini-2.0-flash")
TESSERACT_CMD = os.getenv("TESSERACT_CMD", "")
UPLOAD_DIR = os.path.join(BASE, "uploads")
REPORT_DIR = os.path.join(BASE, "generated_reports")
DB_PATH = os.path.join(BASE, "database", "expertdesk.db")
AUTH_DB_PATH = os.path.join(BASE, "database", "team_auth.sqlite3")
SESSION_COOKIE_SECURE = os.getenv("SESSION_COOKIE_SECURE", "false").strip().lower() in ("1", "true", "yes")
ALLOWED = {"pdf", "jpg", "jpeg", "png", "xlsx", "csv"}
MAX_MB = 10
