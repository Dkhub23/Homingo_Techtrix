import os
import secrets
import tempfile
from dotenv import load_dotenv
BASE = os.path.dirname(os.path.abspath(__file__))
load_dotenv(os.path.join(BASE, ".env"))
SECRET_KEY_PATH = os.path.join(BASE, "instance", "secret_key")

def _load_secret_key(key_path=None):
    configured_key = os.getenv("SECRET_KEY")
    if configured_key:
        return configured_key

    key_path = key_path or SECRET_KEY_PATH
    key_dir = os.path.dirname(key_path)
    os.makedirs(key_dir, exist_ok=True)
    try:
        with open(key_path, "r", encoding="ascii") as key_file:
            secret_key = key_file.read().strip()
    except FileNotFoundError:
        secret_key = secrets.token_hex(32)
        descriptor, temporary_path = tempfile.mkstemp(prefix=".secret-key-", dir=key_dir)
        try:
            with os.fdopen(descriptor, "w", encoding="ascii") as key_file:
                key_file.write(secret_key)
                key_file.flush()
                os.fsync(key_file.fileno())
            try:
                os.link(temporary_path, key_path)
            except FileExistsError:
                pass
        finally:
            if os.path.exists(temporary_path):
                os.remove(temporary_path)
        with open(key_path, "r", encoding="ascii") as key_file:
            secret_key = key_file.read().strip()

    if not secret_key:
        raise RuntimeError(f"Flask secret key file is empty: {key_path}")
    return secret_key

SECRET_KEY = _load_secret_key()
GEMINI_API_KEY = os.getenv("GEMINI_API_KEY", "")   # server-side only, never sent to the browser
GEMINI_MODEL = os.getenv("GEMINI_MODEL", "gemini-2.0-flash")
GEMINI_VISION_FALLBACK = os.getenv("GEMINI_VISION_FALLBACK", "true").strip().lower() in ("1", "true", "yes")
TESSERACT_CMD = os.getenv("TESSERACT_CMD", "")
ANTIWORD_CMD = os.getenv("ANTIWORD_CMD", "")
UPLOAD_DIR = os.path.join(BASE, "uploads")
REPORT_DIR = os.path.join(BASE, "generated_reports")
DB_PATH = os.path.join(BASE, "database", "expertdesk.db")
AUTH_DB_PATH = os.path.join(BASE, "database", "team_auth.sqlite3")
SESSION_COOKIE_SECURE = os.getenv("SESSION_COOKIE_SECURE", "false").strip().lower() in ("1", "true", "yes")
ALLOWED = {"pdf", "jpg", "jpeg", "png", "doc", "docx", "xls", "xlsx", "csv"}
MAX_MB = 10
DEFAULT_INVOICE_ROUNDING_TOLERANCE = os.getenv("INVOICE_ROUNDING_TOLERANCE", "0.01")
MAX_INVOICE_ROUNDING_TOLERANCE = "1.00"
EXPENSE_CATEGORY_KEYWORDS = {
    "Travel": ("flight", "hotel", "airline", "booking"),
    "Food": ("restaurant", "cafe", "pizza", "meal", "food", "swiggy", "zomato"),
    "Office supplies": ("stationery", "paper", "pen", "printer", "office"),
    "Transport": ("uber", "ola", "taxi", "fuel", "petrol", "metro", "ride"),
    "Software": ("software", "subscription", "license", "saas", "cloud", "hosting"),
}
