import hmac
import json
import logging
import os
from urllib.parse import urlparse
from zoneinfo import ZoneInfo

from flask import Flask, abort, has_request_context, jsonify, render_template, render_template_string, request
from sqlalchemy import create_engine, text
from sqlalchemy.exc import SQLAlchemyError
from werkzeug.exceptions import HTTPException

from .config import Config
from .errors import AppError
from .extensions import db, login_manager
from .logger import get_logger

logger = get_logger()

fallback_log = logging.getLogger("fallback")
if not fallback_log.handlers:
    _h = logging.StreamHandler()
    _h.setFormatter(logging.Formatter("%(asctime)s %(message)s"))
    fallback_log.addHandler(_h)
    fallback_log.setLevel(logging.INFO)
    fallback_log.propagate = False

REQUIRED_ENV_VARS = ["SECRET_KEY", "DATABASE_URL", "LOG_PATH", "STORAGE_PATH", "PUBLIC_BASE_URL"]

PUBLIC_MSG = ("The service is temporarily unavailable. "
              "Please try again later or contact your administrator.")


def _redact(msg):
    url = os.environ.get("DATABASE_URL", "")
    for secret in filter(None, [url, urlparse(url).password]):
        msg = msg.replace(secret, "***")
    return msg


def _check_writable(path):
    os.makedirs(path, exist_ok=True)
    probe = os.path.join(path, ".write_test")
    with open(probe, "w") as f:
        f.write("test")
    os.remove(probe)


def preflight(config_class=Config):
    missing = [var for var in REQUIRED_ENV_VARS if not os.environ.get(var)]
    if missing:
        return "Missing configuration", f"The following environment variables are not set: {', '.join(missing)}"

    if len(os.environ["SECRET_KEY"]) < 32:
        return "Invalid configuration", "SECRET_KEY must be at least 32 characters"
    if not urlparse(os.environ["PUBLIC_BASE_URL"]).scheme == "https":
        return "Invalid configuration", "PUBLIC_BASE_URL must start with https://"
    initial = os.environ.get("INITIAL_PASSWORD", "")
    if initial and not 12 <= len(initial.encode("utf-8")) <= 72:
        return "Invalid configuration", "INITIAL_PASSWORD must be 12–72 bytes"

    for var, title in (("LOG_PATH", "Log path not writable"), ("STORAGE_PATH", "Storage path not writable")):
        path = str(getattr(config_class, var))
        try:
            _check_writable(path)
            if var == "STORAGE_PATH":
                for sub in ("attachments", "documents"):
                    _check_writable(os.path.join(path, sub))
        except OSError as e:
            return title, f"Cannot write to {var} '{path}': {e}"

    for name in ("FIELD_DEFINITIONS_PATH", "TRANSLATIONS_NL_PATH"):
        path = getattr(config_class, name)
        try:
            json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError) as e:
            return "Application files missing", f"Cannot read {path.name}: {e}"

    try:
        test_engine = create_engine(os.environ["DATABASE_URL"])
        with test_engine.connect() as conn:
            conn.execute(text("SELECT 1"))
        test_engine.dispose()
    except SQLAlchemyError as e:
        return "Database connection failed", _redact(str(e))
    except Exception as e:
        return "Invalid database configuration", _redact(f"{type(e).__name__}: {e}")
    return None


CSP = ("default-src 'self'; script-src 'self'; "
       "style-src 'self' 'unsafe-inline' https://fonts.googleapis.com; font-src 'self' https://fonts.gstatic.com; "
       "img-src 'self' data: blob:; connect-src 'self'; frame-src 'self'; object-src 'self'; "
       "frame-ancestors 'self'; base-uri 'none'; form-action 'self'")


def ensure_schema(app):
    from sqlalchemy import inspect, select
    from .models import Employer

    with app.app_context():
        if inspect(db.engine).has_table("users"):
            return
        logger.info("Empty database: creating the schema from models.py")
        db.create_all()
        for name in ("RETIVA", "RINOTA", "RINTEMA", "COSTERRA"):
            if not db.session.scalar(select(Employer.id).where(Employer.name == name)):
                db.session.add(Employer(name=name, country="Lithuania", is_active=True))
        db.session.commit()


def create_app(config_class=Config):
    failure = preflight(config_class)
    if failure:
        return create_error_app(*failure)

    try:
        app = Flask(__name__, template_folder="../templates", static_folder="../static", static_url_path="")
        app.config.from_object(config_class)
        get_logger(app.config["LOG_PATH"])
        if app.config["TRUST_PROXY"]:
            from werkzeug.middleware.proxy_fix import ProxyFix
            app.wsgi_app = ProxyFix(app.wsgi_app, x_for=1, x_proto=1, x_host=1)

        db.init_app(app)
        login_manager.init_app(app)

        from . import models
        from . import security
        from .routes import register_routes
        register_routes(app)

        from .cli import register_cli
        register_cli(app)

        @app.before_request
        def _guards():
            security.csrf_protect()
            return security.enforce_password_change()

        @app.after_request
        def _headers(resp):
            resp.headers.setdefault("Content-Security-Policy", CSP)
            resp.headers["X-Content-Type-Options"] = "nosniff"
            resp.headers["X-Frame-Options"] = "SAMEORIGIN"
            resp.headers["Referrer-Policy"] = "no-referrer"
            if request.endpoint != "static":
                resp.headers["Cache-Control"] = "no-store, private"
            return resp

        tz = ZoneInfo(app.config["DISPLAY_TZ"])

        @app.template_filter("dt")
        def _dt(value, fmt="%Y-%m-%d %H:%M"):
            return value.astimezone(tz).strftime(fmt) if value else "—"

        from flask_login import current_user
        from . import web

        app.jinja_env.tests["upper_equals"] = lambda value, other: str(value or "").upper() == other
        app.jinja_env.tests["cla_limit_set"] = lambda key, cla: getattr(cla, key, None) is not None

        @app.context_processor
        def _ctx():
            first_page = "/"
            if has_request_context() and current_user and current_user.is_authenticated:
                try:
                    first_page = web.first_page_for(current_user)
                except AppError:
                    pass
            return dict(csrf_token=security.csrf_token, has_permission=security.has_permission,
                        app_name=app.config["APP_NAME"], company=app.config["COMPANY"],
                        role_labels=web.ROLE_LABELS, status_labels=web.STATUS_LABELS,
                        section_pages=web.SECTION_PAGES, first_page=first_page)

        @app.route("/healthz")
        def healthz():
            return jsonify(ok=True), 200

        def _err(code, title, text_):
            if security.wants_json() or (request.method != "GET" and not request.form):
                return jsonify(ok=False, error=text_), code
            return render_template("error.html", code=code, title=title, text=text_), code

        @app.errorhandler(AppError)
        def _app_error(e):
            if e.status >= 500:
                logger.error("AppError %s on %s: %s", e.status, request.path, e.message)
            return _err(e.status, "Request failed", e.message)

        app.register_error_handler(400, lambda e: _err(400, "Bad request", getattr(e, "description", "") or "The request could not be understood."))
        app.register_error_handler(403, lambda e: _err(403, "No access", "You don't have rights to this page. Please contact an admin."))
        app.register_error_handler(404, lambda e: _err(404, "Not found", "This page does not exist."))
        app.register_error_handler(405, lambda e: _err(405, "Not allowed", "This action is not allowed here."))
        app.register_error_handler(413, lambda e: _err(413, "Too large", "The upload is too large."))

        @app.errorhandler(Exception)
        def _500(e):
            if isinstance(e, HTTPException):
                return e
            db.session.rollback()
            logger.exception("Unhandled error on %s %s", request.method, request.path)
            return _err(500, "Something went wrong", "An unexpected error happened. It has been logged.")

        ensure_schema(app)

        logger.info("Laista started (%s blueprints)", len(app.blueprints))
        return app

    except Exception as e:
        fallback_log.exception("App initialisation failed")
        return create_error_app("Application failed to start", _redact(f"{type(e).__name__}: {e}"))


# --------------------------------------------------------------------------- fallback app
PUBLIC_PAGE = """<!doctype html><html lang="en"><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>Temporarily unavailable</title>
<body style="font-family:system-ui,sans-serif;max-width:32rem;margin:15vh auto;padding:0 1rem">
<h1>Temporarily unavailable</h1><p>{{ msg }}</p></body></html>"""

DIAG_PAGE = """<!doctype html><meta charset="utf-8"><title>Diagnostics</title>
<body style="font-family:system-ui,sans-serif;max-width:48rem;margin:10vh auto;padding:0 1rem">
<h1>{{ title }}</h1><pre style="white-space:pre-wrap">{{ details }}</pre></body>"""


def create_error_app(title, details):
    fallback_log.error("FALLBACK MODE - %s: %s", title, details)

    fallback = Flask(__name__)
    token = os.environ.get("ADMIN_DIAG_TOKEN", "")

    @fallback.after_request
    def headers(resp):
        resp.headers["Cache-Control"] = "no-store"
        resp.headers["Retry-After"] = "60"
        resp.headers["X-Content-Type-Options"] = "nosniff"
        return resp

    @fallback.get("/_diag")
    def diag():
        given = request.args.get("token", "")
        if not token or not hmac.compare_digest(given.encode(), token.encode()):
            abort(404)
        return render_template_string(DIAG_PAGE, title=title, details=details), 503

    @fallback.route("/", defaults={"path": ""}, methods=["GET", "POST", "PUT", "PATCH", "DELETE"])
    @fallback.route("/<path:path>", methods=["GET", "POST", "PUT", "PATCH", "DELETE"])
    def unavailable(path):
        if request.method != "GET":
            return jsonify(ok=False, error=PUBLIC_MSG), 503
        return render_template_string(PUBLIC_PAGE, msg=PUBLIC_MSG), 503

    return fallback
