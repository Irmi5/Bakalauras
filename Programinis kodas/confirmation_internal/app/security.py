import hmac
import secrets
from functools import wraps

import bcrypt
from flask import current_app, g, redirect, request, session, url_for
from flask_login import current_user

from .errors import fail
from .extensions import db, login_manager
from .models import INTERNAL_ROLES, User, UserSectionPermission

# --------------------------------------------------------------------------- passwords
MIN_PASSWORD_LENGTH = 12
MAX_PASSWORD_BYTES = 72  # bcrypt ignores everything after 72 bytes


def hash_password(password):
    return bcrypt.hashpw(password.encode("utf-8")[:MAX_PASSWORD_BYTES], bcrypt.gensalt()).decode("utf-8")


def check_password(password, password_hash):
    # Hashes created by the old PHP version use the $2y$ prefix, which is identical to $2b$.
    stored = str(password_hash or "").replace("$2y$", "$2b$").encode("utf-8")
    try:
        return bcrypt.checkpw(str(password).encode("utf-8")[:MAX_PASSWORD_BYTES], stored)
    except (TypeError, ValueError):
        return False


def password_problem(password, confirm):
    if password != confirm:
        return "The new passwords do not match."
    if len(password) < MIN_PASSWORD_LENGTH:
        return f"Use a password of at least {MIN_PASSWORD_LENGTH} characters."
    if len(password.encode("utf-8")) > MAX_PASSWORD_BYTES:
        return f"The password is too long (maximum {MAX_PASSWORD_BYTES} bytes)."
    return None


# --------------------------------------------------------------------------- login manager
login_manager.login_view = "auth.login"
login_manager.session_protection = "strong"


@login_manager.user_loader
def load_user(session_id):
    try:
        user_id, version = (int(part) for part in str(session_id).split(":", 1))
    except ValueError:
        return None
    user = db.session.get(User, user_id)
    if user is None or not user.is_active or int(user.session_version) != version:
        return None
    if user.role not in current_app.config["PORTAL_ROLES"]:
        return None
    return user


@login_manager.unauthorized_handler
def _unauthorized():
    if wants_json():
        fail("Please sign in to continue", 401)
    return redirect(url_for("auth.login", next=request.full_path if request.method == "GET" else None))


def wants_json():
    return (request.path.startswith("/api/")
            or request.accept_mimetypes.best == "application/json"
            or request.headers.get("X-Requested-With") == "fetch")


def portal_of(role):
    return "internal" if role in INTERNAL_ROLES else "external"


# --------------------------------------------------------------------------- CSRF
CSRF_SESSION_KEY = "_csrf"
CSRF_FIELD = "csrf_token"
CSRF_HEADER = "X-CSRF-Token"


def csrf_token():
    token = session.get(CSRF_SESSION_KEY)
    if not token:
        token = session[CSRF_SESSION_KEY] = secrets.token_urlsafe(32)
    return token


def csrf_protect():
    if request.method in ("GET", "HEAD", "OPTIONS"):
        return None
    if request.path.startswith("/api/external/"):
        return None  # server-to-server API for the External portal: protected by its service token instead
    expected = session.get(CSRF_SESSION_KEY, "")
    given = request.headers.get(CSRF_HEADER) or request.form.get(CSRF_FIELD, "")
    if not expected or not given or not hmac.compare_digest(str(given), str(expected)):
        fail("Your session has expired. Reload the page and try again.", 400)
    return None


def rotate_csrf_token():
    session[CSRF_SESSION_KEY] = secrets.token_urlsafe(32)


# --------------------------------------------------------------------------- permissions
SECTIONS = ("dashboard", "confirmations", "employees", "accounts", "organizations", "activity", "settings")
ACTIONS = ("view", "create", "edit", "delete")
ROLE_SECTIONS = {
    "admin": SECTIONS,
    "personalas": SECTIONS,
    "kam": SECTIONS,
    "agentura": ("dashboard", "confirmations", "employees"),
    "klientas": ("dashboard", "confirmations", "employees"),
    "darbuotojas": ("dashboard", "confirmations", "employees"),
}


def permitted_sections(role):
    return ROLE_SECTIONS.get(role, ())


def default_section_permissions(role):
    allowed = permitted_sections(role)
    if role == "admin":
        return {section: dict.fromkeys(ACTIONS, 1) for section in allowed}
    result = {section: dict.fromkeys(ACTIONS, 0) for section in allowed}
    for section in ("dashboard", "confirmations", "employees"):
        if section in result:
            result[section]["view"] = 1
    if role in ("personalas", "agentura", "klientas"):
        result["confirmations"].update(create=1, edit=1)
    if role == "personalas":
        for section in ("employees", "accounts", "organizations"):
            result[section].update(view=1, create=1, edit=1)
        result["activity"]["view"] = 1
        result["settings"].update(view=1, create=1, edit=1, delete=1)
    if role == "kam":
        result["settings"]["view"] = 1
        result["activity"]["view"] = 1
    return result


def load_section_permissions(user):
    if user.role == "admin":
        return default_section_permissions("admin")
    values = {section: dict.fromkeys(ACTIONS, 0) for section in permitted_sections(user.role)}
    rows = db.session.scalars(db.select(UserSectionPermission).filter_by(user_id=user.id))
    for row in rows:
        if row.section in values:
            values[row.section] = {action: int(getattr(row, "allow_" + action)) for action in ACTIONS}
    return values


def save_section_permissions(user_id, permissions):
    db.session.execute(db.delete(UserSectionPermission).filter_by(user_id=user_id))
    for section, rights in permissions.items():
        db.session.add(UserSectionPermission(user_id=user_id, section=section,
                                             **{"allow_" + action: bool(rights[action]) for action in ACTIONS}))


def permissions_for(user):
    cache = g.setdefault("section_permissions", {})
    if user.id not in cache:
        cache[user.id] = load_section_permissions(user)
    return cache[user.id]


def has_permission(user, section, action="view"):
    if section not in SECTIONS or action not in ACTIONS:
        raise ValueError(f"Unknown permission {section}/{action}")
    if section not in permitted_sections(user.role):
        return False
    if user.role == "admin":
        return True
    return bool(permissions_for(user).get(section, {}).get(action, 0))


def require_permission(user, section, action="view"):
    if not has_permission(user, section, action):
        fail(f"{section.capitalize()}: {action.capitalize()} permission is required", 403)


def require_internal(user):
    if user.role not in INTERNAL_ROLES:
        fail("Admin, Personnel or KAM access is required", 403)


# --------------------------------------------------------------------------- route decorators
def permission_required(section, action="view"):
    def decorator(view):
        @wraps(view)
        def wrapper(*args, **kwargs):
            if not current_user.is_authenticated:
                return login_manager.unauthorized()
            require_permission(current_user, section, action)
            return view(*args, **kwargs)
        return wrapper
    return decorator


def internal_required(view):
    @wraps(view)
    def wrapper(*args, **kwargs):
        if not current_user.is_authenticated:
            return login_manager.unauthorized()
        require_internal(current_user)
        return view(*args, **kwargs)
    return wrapper


PASSWORD_CHANGE_ALLOWED = {"auth.login", "auth.login_submit", "auth.logout", "auth.change_password",
                           "auth.change_password_submit", "auth.forgot_password", "auth.forgot_password_submit",
                           "auth.reset_password", "auth.reset_password_submit", "static", "healthz"}


def enforce_password_change():
    if (current_user.is_authenticated and current_user.must_change_password
            and request.endpoint not in PASSWORD_CHANGE_ALLOWED):
        if wants_json():
            fail("Password change required before continuing", 403)
        return redirect(url_for("auth.change_password"))
    return None
