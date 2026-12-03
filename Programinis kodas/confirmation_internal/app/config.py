import os
from datetime import timedelta
from pathlib import Path

from dotenv import load_dotenv

ROOT = Path(__file__).resolve().parent.parent
load_dotenv(ROOT / ".env")


def _flag(name, default="false"):
    return os.environ.get(name, default).strip().lower() in ("1", "true", "yes", "on")


def _path(name, default):
    value = Path(os.environ.get(name) or default).expanduser()
    return (value if value.is_absolute() else ROOT / value).resolve()


class Config:
    APP_NAME = os.environ.get("APP_NAME", "Laista")
    COMPANY = os.environ.get("COMPANY", "Laista Group")
    DISPLAY_TZ = os.environ.get("DISPLAY_TZ", "Europe/Amsterdam")

    SECRET_KEY = os.environ.get("SECRET_KEY")
    TRUST_PROXY = _flag("TRUST_PROXY")

    # Database
    SQLALCHEMY_DATABASE_URI = os.environ.get("DATABASE_URL")
    SQLALCHEMY_ENGINE_OPTIONS = {"pool_pre_ping": True, "pool_recycle": 1800}
    SQLALCHEMY_TRACK_MODIFICATIONS = False

    # Paths
    LOG_PATH = _path("LOG_PATH", "logs")
    STORAGE_PATH = _path("STORAGE_PATH", "storage")
    FIELD_DEFINITIONS_PATH = ROOT / "app" / "data" / "field_definitions.json"
    TRANSLATIONS_NL_PATH = ROOT / "app" / "data" / "translations_nl.json"

    # This application is the Internal portal: only these roles may sign in.
    PORTAL = "internal"
    PORTAL_ROLES = ("admin", "personalas", "kam")

    # Sessions
    SESSION_COOKIE_NAME = "confirmations_internal_sid"
    SESSION_COOKIE_HTTPONLY = True
    SESSION_COOKIE_SAMESITE = "Strict"
    SESSION_COOKIE_SECURE = _flag("SESSION_COOKIE_SECURE", "true")
    PERMANENT_SESSION_LIFETIME = timedelta(hours=int(os.environ.get("SESSION_HOURS", "8")))
    REMEMBER_COOKIE_DURATION = timedelta(0)

    # Uploads
    MAX_CONTENT_LENGTH = 11 * 1024 * 1024

    # Accounts
    INITIAL_PASSWORD = os.environ.get("INITIAL_PASSWORD", "")
    MAX_FAILED_LOGINS = int(os.environ.get("MAX_FAILED_LOGINS", "5"))

    # Password reset email
    PUBLIC_BASE_URL = os.environ.get("PUBLIC_BASE_URL", "").strip().rstrip("/")
    SMTP_HOST = os.environ.get("SMTP_HOST", "").strip()
    SMTP_PORT = int(os.environ.get("SMTP_PORT", "587") or 587)
    SMTP_USER = os.environ.get("SMTP_USER", "").strip()
    SMTP_PASSWORD = os.environ.get("SMTP_PASSWORD", "")
    SMTP_FROM = os.environ.get("SMTP_FROM", "").strip()
    SMTP_SSL = _flag("SMTP_SSL")
    SMTP_STARTTLS = _flag("SMTP_STARTTLS", "true")
