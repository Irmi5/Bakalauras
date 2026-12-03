from flask import flash, redirect, url_for

from .errors import AppError, fail
from .extensions import db

ROLE_LABELS = {"admin": "Admin", "personalas": "Personnel", "kam": "KAM",
               "agentura": "Agency", "klientas": "Client", "darbuotojas": "Employee"}
STATUS_LABELS = {"draft": "Draft", "pending": "Pending review", "changes_required": "Changes required",
                 "approved": "Approved", "transferred": "Transferred"}

SECTION_PAGES = {
    "dashboard": ("dashboard.dashboard", "Overview"),
    "confirmations": ("confirmations.confirmations", "Confirmations"),
    "employees": ("employees.employees", "Employees"),
    "accounts": ("accounts.accounts", "User accounts"),
    "organizations": ("organizations.organizations", "Organizations"),
    "activity": ("activity.activity", "Audit history"),
    "settings": ("settings.settings", "Settings"),
}


def first_page_for(user):
    from .security import has_permission
    for section, (endpoint, _label) in SECTION_PAGES.items():
        if has_permission(user, section, "view"):
            return url_for(endpoint)
    fail("No section is available for your account. Please contact an administrator.", 403)

def form_result(back_url, fn, *args, **kwargs):
    try:
        return fn(*args, **kwargs)
    except AppError as error:
        db.session.rollback()
        if error.status in (401,):
            raise
        flash(error.message, "error")
        return redirect(back_url)

def positive_int(value, label="value", allow_zero=False):
    if isinstance(value, bool):
        fail(f"Invalid {label}", 422)
    try:
        number = int(str(value).strip())
    except (TypeError, ValueError):
        fail(f"Invalid {label}", 422)
    if number < (0 if allow_zero else 1):
        fail(f"Invalid {label}", 422)
    return number

def optional_int(value, label="value"):
    if value in (None, "", "0", 0):
        return None
    return positive_int(value, label)

def text(form, key, limit, required=False, label=None):
    raw = form.get(key) or ""
    if not isinstance(raw, str):
        fail(f"Invalid {label or key}", 422)
    raw = raw.strip()
    if len(raw) > limit or (required and not raw):
        fail(f"Check the {label or key.replace('_', ' ')} field", 422)
    return raw or None
