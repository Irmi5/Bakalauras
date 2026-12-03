import hmac
import io
import ipaddress
import os
import re
import secrets
import shutil
import smtplib
import ssl
import uuid
import zipfile
from datetime import date, datetime, time, timedelta
from decimal import Decimal, InvalidOperation
from email.message import EmailMessage
from functools import wraps
from pathlib import Path, PureWindowsPath
from urllib.parse import quote, urlparse

from flask import current_app, g, jsonify, request, send_file
from sqlalchemy import delete as sql_delete
from sqlalchemy import exists, func, select, text, update
from sqlalchemy.orm import aliased

from ...audit import audit, audit_section
from ...documents import document_response, has_pdf
from ...errors import AppError, fail
from ...extensions import db
from ...fields import FIELDS, grouped_values, label, validate_submit
from ...logger import get_logger
from ...models import (EXTERNAL_ROLES, Agency, AssignmentHistory, AuditLog, Cla, Client, Confirmation,
                       ConfirmationAttachment, CorrectionRequest, Employee, Employer, EndClient, PasswordResetToken,
                       Profession, User, UserScope)
from ...scope import confirmation_dict, confirmation_scope, get_confirmation
from ...security import (ACTIONS, check_password, has_permission, hash_password, load_section_permissions,
                         password_problem)
from ...web import optional_int, positive_int
from ..auth.auth_functions import (EMAIL_PATTERN, INACTIVE_MESSAGE, INVALID_MESSAGE, LOCKED_MESSAGE,
                                   RESET_GENERIC_MESSAGE, RESET_INVALID_MESSAGE, _digest, _mail_configured, _throttled)
from ..confirmations.confirmations_functions import (_correction_reason, _corrections, list_confirmations,
                                                      require_employee_id_attachment, validate_end_client_master)

logger = get_logger()


PREFIX = "/api/external"
MIN_TOKEN_LENGTH = 32


def _service_token():
    return os.environ.get("EXTERNAL_API_TOKEN", "")


def _check_service_token():
    expected = _service_token()
    if len(expected) < MIN_TOKEN_LENGTH:
        fail("The External portal API is not configured", 503)
    header = request.headers.get("Authorization", "")
    given = header[7:] if header.startswith("Bearer ") else ""
    if not given or not hmac.compare_digest(given.encode(), expected.encode()):
        fail("Not found", 404)
    forwarded = request.headers.get("X-Client-IP", "").strip()
    if forwarded:
        try:
            request.environ["REMOTE_ADDR"] = str(ipaddress.ip_address(forwarded))
        except ValueError:
            pass


def _load_acting_user():
    try:
        user_id, version = (int(part) for part in request.headers.get("X-Acting-User", "").split(":", 1))
    except ValueError:
        fail("Please sign in to continue", 401)
    user = db.session.get(User, user_id)
    if (user is None or not user.is_active or int(user.session_version) != version
            or user.role not in EXTERNAL_ROLES):
        fail("Session expired", 401)
    return user


def service_only(view):
    @wraps(view)
    def wrapper(*args, **kwargs):
        _check_service_token()
        return view(*args, **kwargs)
    return wrapper


def acting_user(section=None, action="view", allow_password_change=False):
    def decorator(view):
        @wraps(view)
        def wrapper(*args, **kwargs):
            _check_service_token()
            user = _load_acting_user()
            if user.must_change_password and not allow_password_change:
                fail("Password change required before continuing", 403)
            if section and not has_permission(user, section, action):
                fail(f"{section.capitalize()}: {action.capitalize()} permission is required", 403)
            g.api_user = user
            return view(user, *args, **kwargs)
        return wrapper
    return decorator


def require(user, section, action):
    if not has_permission(user, section, action):
        fail(f"{section.capitalize()}: {action.capitalize()} permission is required", 403)


def user_payload(user):
    permissions = load_section_permissions(user)
    return {"id": user.id, "version": int(user.session_version), "full_name": user.full_name, "email": user.email,
            "role": user.role, "employee_id": user.employee_id,
            "must_change_password": bool(user.must_change_password),
            "permissions": {section: {action: int(rights.get(action, 0)) for action in ACTIONS}
                            for section, rights in permissions.items()}}


def to_json(value):
    if isinstance(value, dict):
        return {key: to_json(item) for key, item in value.items()}
    if isinstance(value, (list, tuple)):
        return [to_json(item) for item in value]
    if hasattr(value, "_asdict"):
        return to_json(value._asdict())
    if isinstance(value, Decimal):
        return format(value.normalize(), "f")
    if isinstance(value, datetime):
        return value.isoformat(sep=" ", timespec="seconds")
    if isinstance(value, (date, time)):
        return value.isoformat()
    if isinstance(value, timedelta):
        seconds = int(value.total_seconds())
        return f"{seconds // 3600:02d}:{seconds % 3600 // 60:02d}:{seconds % 60:02d}"
    if isinstance(value, (bytes, bytearray)):
        return bytes(value).decode("utf-8", errors="replace")
    return value


def ok(data=None, status=200):
    response = jsonify({"ok": True, **to_json(data or {})})
    response.status_code = status
    return response


def json_errors(blueprint):
    @blueprint.errorhandler(AppError)
    def _api_error(error):
        db.session.rollback()
        payload = {"ok": False, "error": error.message}
        if getattr(error, "fields", None):
            payload["fields"] = list(error.fields)
        return jsonify(payload), error.status
    return blueprint


def body():
    data = request.get_json(silent=True)
    if not isinstance(data, dict):
        fail("Invalid JSON request", 400)
    return data

# ====================================================================================================
# Sign-in, password change and password reset (External accounts)
# ====================================================================================================
RESET_PORTAL = "external"


# --------------------------------------------------------------------------- sign in
def authenticate(email, password):
    max_failures = current_app.config["MAX_FAILED_LOGINS"]
    user = db.session.scalar(select(User).where(User.email == email).with_for_update())
    outcome = None
    if user is None or user.role not in EXTERNAL_ROLES:
        outcome = (INVALID_MESSAGE, 401)
    elif not user.active:
        outcome = (INACTIVE_MESSAGE, 403)
    elif user.is_locked:
        outcome = (LOCKED_MESSAGE, 423)
    elif check_password(password, user.password_hash):
        if user.failed_login_attempts:
            user.failed_login_attempts = 0
        db.session.commit()
        return user
    else:
        failures = min(max_failures, int(user.failed_login_attempts) + 1)
        user.failed_login_attempts = failures
        if failures >= max_failures:
            user.is_locked = True
            user.locked_at = func.utc_timestamp()
            user.session_version = User.session_version + 1
            outcome = (LOCKED_MESSAGE, 423)
        else:
            outcome = (f"{INVALID_MESSAGE} Attempts remaining: {max_failures - failures}.", 401)
    db.session.commit()
    fail(*outcome)


def login():
    data = body()
    email = str(data.get("email") or "").strip().lower()
    password = str(data.get("password") or "")
    user = authenticate(email, password)
    return ok({"user": user_payload(user)})


def me(user):
    return ok({"user": user_payload(user)})


# --------------------------------------------------------------------------- change password
def change_password(user):
    data = body()
    old = str(data.get("current_password") or "")
    new = str(data.get("new_password") or "")
    confirm = str(data.get("confirm_password") or "")
    if not check_password(old, user.password_hash):
        fail("Current password is incorrect", 422)
    problem = password_problem(new, confirm) or ("Choose a password different from the current one." if new == old else None)
    if problem:
        fail(problem, 422)
    user.password_hash = hash_password(new)
    user.must_change_password = False
    user.session_version = int(user.session_version) + 1
    audit(None, user.id, "password_changed")
    db.session.commit()
    return ok({"user": user_payload(user)})


# --------------------------------------------------------------------------- password reset
def _reset_link(base_url, token):
    parsed = urlparse(str(base_url or ""))
    if parsed.scheme != "https" or not parsed.netloc:
        fail("Password reset is not configured. Please contact the administrator.", 503)
    return str(base_url).rstrip("/") + "/reset-password?token=" + quote(token, safe="")


def _send_reset_email(email, link):
    config = current_app.config
    message = EmailMessage()
    message["From"] = config["SMTP_FROM"]
    message["To"] = email
    message["Subject"] = "Laista password reset"
    message.set_content(
        "A password reset was requested for your Laista External account.\n\n"
        f"Use the following link to set a new password:\n{link}\n\n"
        "The link expires in 30 minutes and can only be used once.\n"
        "If you did not request a password reset, ignore this email.\n\nLaista Workspace")
    context = ssl.create_default_context()
    if config["SMTP_SSL"]:
        smtp = smtplib.SMTP_SSL(config["SMTP_HOST"], config["SMTP_PORT"], timeout=15, context=context)
    else:
        smtp = smtplib.SMTP(config["SMTP_HOST"], config["SMTP_PORT"], timeout=15)
    with smtp:
        if not config["SMTP_SSL"]:
            smtp.ehlo()
            smtp.starttls(context=context)
            smtp.ehlo()
        if config["SMTP_USER"]:
            smtp.login(config["SMTP_USER"], config["SMTP_PASSWORD"])
        smtp.send_message(message)


def forgot_password():
    data = body()
    if not _mail_configured():
        fail("Password reset is not configured. Please contact the administrator.", 503)
    email = str(data.get("email") or "").strip().lower()
    if len(email) > 190 or not EMAIL_PATTERN.fullmatch(email):
        fail("Enter a valid email address", 422)
    _reset_link(data.get("reset_base_url"), "check")
    ip_limited = _throttled(_digest(f"reset-ip-{RESET_PORTAL}-{request.remote_addr or 'unknown'}"), 100)
    email_limited = _throttled(_digest("reset-email-" + email), 3)
    db.session.commit()
    if ip_limited or email_limited:
        return ok({"message": RESET_GENERIC_MESSAGE})
    user = db.session.scalar(select(User).where(User.email == email))
    if user is None or not user.active or user.is_locked or user.role not in EXTERNAL_ROLES:
        return ok({"message": RESET_GENERIC_MESSAGE})
    token = secrets.token_urlsafe(48)
    digest = _digest(token)
    db.session.add(PasswordResetToken(user_id=user.id, portal=RESET_PORTAL, token_hash=digest,
                                      expires_at=func.date_add(func.utc_timestamp(), text("INTERVAL 30 MINUTE"))))
    db.session.commit()
    try:
        _send_reset_email(user.email, _reset_link(data.get("reset_base_url"), token))
    except (OSError, smtplib.SMTPException, ValueError, AppError):
        logger.exception("Password reset email delivery failed")
        db.session.execute(update(PasswordResetToken).where(PasswordResetToken.token_hash == digest)
                           .values(used_at=func.utc_timestamp()))
        db.session.commit()
    return ok({"message": RESET_GENERIC_MESSAGE})


def reset_password():
    data = body()
    token = str(data.get("token") or "")
    password = str(data.get("new_password") or "")
    confirm = str(data.get("confirm_password") or "")
    if not 30 <= len(token) <= 180 or not re.fullmatch(r"[A-Za-z0-9_\-]+", token):
        fail(RESET_INVALID_MESSAGE, 410)
    problem = password_problem(password, confirm)
    if problem:
        fail(problem, 422)
    row = db.session.execute(
        select(PasswordResetToken, User).join(User, User.id == PasswordResetToken.user_id)
        .where(PasswordResetToken.token_hash == _digest(token), PasswordResetToken.portal == RESET_PORTAL,
               PasswordResetToken.used_at.is_(None), PasswordResetToken.expires_at > func.utc_timestamp())
        .with_for_update()).first()
    if row is None or not row.User.active or row.User.is_locked or row.User.role not in EXTERNAL_ROLES:
        db.session.rollback()
        fail(RESET_INVALID_MESSAGE, 410)
    user = row.User
    if check_password(password, user.password_hash):
        db.session.rollback()
        fail("Choose a new password different from the previous one.", 422)
    user.password_hash = hash_password(password)
    user.must_change_password = False
    user.session_version = int(user.session_version) + 1
    db.session.execute(update(PasswordResetToken).where(PasswordResetToken.user_id == user.id,
                                                        PasswordResetToken.used_at.is_(None))
                       .values(used_at=func.utc_timestamp()))
    db.session.commit()
    return ok({"message": "Your password has been updated. You can now sign in."})

# ====================================================================================================
# Confirmations: dashboard, list, detail, form, save, submit, delete
# ====================================================================================================
EDITABLE = ("draft", "changes_required")
PREPARING_ROLES = ("agentura", "klientas")
PUBLISHED = ("approved", "transferred")
RESIDENT_MESSAGE = ("Unfortunately, we are unable to employ workers who are registered as residents in the "
                    "Netherlands. We apologize for any inconvenience this may cause. If you selected Yes by mistake, "
                    "please change your answer to No. Otherwise, please delete this confirmation.")
CHOICES = {
    "yesno": ("yes", "no"),
    "weekday": ("Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday"),
    "travelunit": ("kilometer", "day"),
    "period": ("week", "4weeks", "month"),
}
EDITABLE_FIELDS = [item for item in FIELDS if not item.get("fixed_text")]
FIELD_NAMES = [item["name"] for item in FIELDS]
PERSONAL_FIELDS = [item["name"] for item in FIELDS if item["group"] == "employee"]


class FieldError(AppError):

    def __init__(self, message, fields, status=422):
        super().__init__(message, status)
        self.fields = list(fields)


def _field_fail(message, *fields):
    raise FieldError(message, fields)


def require_preparer(user):
    if user.role not in PREPARING_ROLES:
        fail("Only agencies and clients may prepare confirmations", 403)


# --------------------------------------------------------------------------- dashboard, list, history
def dashboard(user):
    rows = list_confirmations(user, limit=500) if has_permission(user, "confirmations", "view") else []
    stats = {"total": len(rows), "draft": 0, "pending": 0, "changes_required": 0, "approved": 0, "transferred": 0}
    for row in rows:
        if row.status in stats:
            stats[row.status] += 1
    assignments = (_employee_history(user) if user.role == "darbuotojas" and has_permission(user, "employees", "view")
                   else [])
    return ok({"stats": stats, "rows": rows[:8], "assignments": assignments})


def confirmations(user):
    search = (request.args.get("q") or "").strip()[:120]
    status = request.args.get("status") or ""
    return ok({"rows": list_confirmations(user, search=search, status=status)})


def _employee_history(user):
    if user.role != "darbuotojas" or not user.employee_id:
        fail("Employee access required", 403)
    rows = db.session.execute(
        select(AssignmentHistory.start_date, AssignmentHistory.end_date, AssignmentHistory.is_current,
               Confirmation.status, Client.name.label("client_name"), EndClient.name.label("end_client_name"),
               Confirmation.position, Confirmation.id.label("confirmation_id"), Confirmation.reference_code)
        .join(Client, Client.id == AssignmentHistory.client_id)
        .join(EndClient, EndClient.id == AssignmentHistory.end_client_id)
        .join(Confirmation, Confirmation.id == AssignmentHistory.confirmation_id)
        .where(AssignmentHistory.employee_id == user.employee_id)
        .order_by(AssignmentHistory.activated_at.desc())).all()
    return rows


def history(user):
    return ok({"assignments": _employee_history(user)})


# --------------------------------------------------------------------------- detail
def _attachment_rows(record_id, corrections=()):
    marked = {item["field_name"] for item in corrections}
    files = db.session.scalars(select(ConfirmationAttachment).where(ConfirmationAttachment.confirmation_id == record_id)
                               .order_by(ConfirmationAttachment.id)).all()
    return [{"id": item.id, "filename": item.filename, "document_type": item.document_type,
             "size_bytes": item.size_bytes, "created_at": item.created_at,
             "needs_correction": f"attachment:{item.id}" in marked} for item in files]


def _correction_payload(record_id):
    corrections = _corrections(record_id)
    reason_mode, general_reason = _correction_reason(record_id, corrections)
    for item in corrections:
        item["label"] = label(item["field_name"])
    return corrections, reason_mode, general_reason


def _when(value):
    return value.strftime("%Y-%m-%d %H:%M") if value else None


def detail(user, record_id):
    record = confirmation_dict(get_confirmation(user, record_id))
    corrections, reason_mode, general_reason = _correction_payload(record_id)
    history_rows = db.session.execute(
        select(AuditLog.action, AuditLog.created_at, User.full_name.label("actor"))
        .outerjoin(User, User.id == AuditLog.actor_user_id)
        .where(AuditLog.confirmation_id == record_id).order_by(AuditLog.id.desc()).limit(100)).all()
    history_rows = [row for row in history_rows
                    if has_permission(user, audit_section(row.action, record_id), "view")]
    context_items = [
        ("Reference", record["reference_code"], None),
        ("Employer", record["employer_name"], "employer_id"),
        ("Client", record["client_name"], "client_id"),
        ("End client", record["end_client_name"], "end_client_id"),
        ("End client KVK", record["end_client_kvk"], "end_client_kvk"),
        ("End client BTW", record["end_client_btw"], "end_client_btw"),
        ("Created", _when(record["created_at"]), None),
        ("Approved", _when(record["approved_at"]), None),
    ]
    editable = (user.role in PREPARING_ROLES and record["status"] in EDITABLE
                and has_permission(user, "confirmations", "edit"))
    summary = {key: record[key] for key in ("id", "reference_code", "status", "previous_id", "employee_id",
                                             "employer_name", "client_name", "end_client_name", "first_name",
                                             "last_name", "updated_at")}
    return ok({
        "record": summary,
        "context_items": [{"label": name, "value": value, "key": key} for name, value, key in context_items],
        "groups": [{"title": title, "items": items} for title, items in grouped_values(record)],
        "corrections": corrections, "reason_mode": reason_mode, "general_reason": general_reason,
        "attachments": [] if user.role == "darbuotojas" else _attachment_rows(record_id, corrections),
        "history": history_rows,
        "has_pdf": record["status"] in PUBLISHED and has_pdf(record),
        "can_edit": editable,
        "can_transfer": (user.role in PREPARING_ROLES and record["status"] == "approved"
                         and has_permission(user, "confirmations", "create")),
    })


# --------------------------------------------------------------------------- scope helpers
def can_access_client(user, client):
    scope = aliased(UserScope)
    if user.role == "agentura":
        if not client.agency_id:
            return False
        condition = exists().where(scope.user_id == user.id, scope.agency_id == client.agency_id)
    elif user.role == "klientas":
        condition = exists().where(scope.user_id == user.id, scope.client_id == client.id)
    else:
        return False
    return bool(db.session.scalar(select(condition)))


def visible_clients_condition(user):
    scope = aliased(UserScope)
    if user.role == "agentura":
        return exists().where(scope.user_id == user.id, scope.agency_id == Client.agency_id)
    if user.role == "klientas":
        return exists().where(scope.user_id == user.id, scope.client_id == Client.id)
    fail("Not permitted", 403)


def employee_allowed(user, employee_id):
    return bool(db.session.scalar(select(Confirmation.id).where(
        Confirmation.employee_id == employee_id, confirmation_scope(user)).limit(1)))


def assignment_context(user, end_client_id):
    end_client = db.session.get(EndClient, positive_int(end_client_id, "end client")) if end_client_id else None
    if end_client is None or not end_client.is_active:
        _field_fail("End client is not permitted", "end_client_id")
    client = end_client.client
    employer = db.session.get(Employer, client.employer_id)
    if (not client.is_active or employer is None or not employer.is_active or not can_access_client(user, client)):
        _field_fail("Employer or client is not permitted", "end_client_id")
    if client.agency_id:
        agency = db.session.get(Agency, client.agency_id)
        if agency is None or not agency.is_active:
            _field_fail("Employer or client is not permitted", "end_client_id")
        if agency.employer_id is not None and agency.employer_id != client.employer_id:
            _field_fail("The agency Employer does not match this client", "end_client_id")
    return {"employer_id": client.employer_id, "agency_id": client.agency_id, "client_id": client.id,
            "end_client_id": end_client.id}


def _context_payload(context):
    end_client = db.session.get(EndClient, context["end_client_id"])
    client = db.session.get(Client, context["client_id"])
    employer = db.session.get(Employer, context["employer_id"])
    return {"employer_name": employer.name, "client_name": client.name, "end_client_name": end_client.name,
            "end_client_id": end_client.id, "master_kvk": end_client.kvk, "master_btw": end_client.btw}


# --------------------------------------------------------------------------- choices (new confirmation, step 1)
def choices(user):
    require_preparer(user)
    clients = db.session.scalars(select(Client).where(Client.is_active.is_(True), visible_clients_condition(user))
                                 .order_by(Client.name)).all()
    employers = {row.id: row.name for row in db.session.scalars(select(Employer).where(Employer.is_active.is_(True)))}
    client_rows = []
    for client in clients:
        if client.employer_id not in employers:
            continue
        end_clients = [{"id": item.id, "name": item.name} for item in
                       sorted((item for item in client.end_clients if item.is_active), key=lambda item: item.name)]
        if end_clients:
            client_rows.append({"id": client.id, "name": client.name, "employer_name": employers[client.employer_id],
                                "end_clients": end_clients})
    employees = db.session.execute(
        select(Employee.id, Employee.employee_code, Employee.first_name, Employee.last_name)
        .where(exists().where(Confirmation.employee_id == Employee.id, confirmation_scope(user)))
        .order_by(Employee.id.desc()).limit(2000)).all()
    source = None
    copy_id = optional_int(request.args.get("copy"), "confirmation")
    if copy_id:
        record = confirmation_dict(get_confirmation(user, copy_id))
        if record["status"] != "approved":
            fail("Only approved confirmations can be used to transfer an employee.", 409)
        source = {key: record[key] for key in ("id", "reference_code", "first_name", "last_name", "client_name",
                                                "end_client_name", "end_client_id", "employee_id")}
    return ok({"clients": client_rows, "employees": employees, "source": source})


# --------------------------------------------------------------------------- form data
def _reference_lists():
    professions = db.session.scalars(select(Profession.english_name).order_by(Profession.english_name)).all()
    clas = db.session.execute(select(Cla.id, Cla.name, Cla.cla_number, Cla.gross_min, Cla.gross_max, Cla.net_min,
                                     Cla.net_max).order_by(Cla.name)).all()
    return professions, clas


def _values(record, names):
    return {name: record.get(name) for name in names}


def form(user):
    require_preparer(user)
    record_id = optional_int(request.args.get("id"), "confirmation")
    professions, clas = _reference_lists()
    result = {"professions": professions, "clas": clas, "today": date.today()}
    if record_id:
        require(user, "confirmations", "edit")
        record = confirmation_dict(get_confirmation(user, record_id))
        if record["status"] not in EDITABLE:
            fail("Only drafts and returned records may be edited", 409)
        corrections, reason_mode, general_reason = _correction_payload(record_id)
        context = {key: record[key] for key in ("employer_id", "agency_id", "client_id", "end_client_id")}
        values = _values(record, FIELD_NAMES)
        result.update(record={"id": record["id"], "reference_code": record["reference_code"],
                              "status": record["status"], "previous_id": record["previous_id"]},
                      context=_context_payload(context), values=values, corrections=corrections,
                      reason_mode=reason_mode, general_reason=general_reason,
                      attachments=_attachment_rows(record_id, corrections))
        return ok(result)

    require(user, "confirmations", "create")
    context = assignment_context(user, request.args.get("end_client_id"))
    values = {"doc_id_copy": "yes"}
    copy_id = optional_int(request.args.get("copy"), "confirmation")
    employee_id = optional_int(request.args.get("employee_id"), "employee")
    if copy_id:
        source = confirmation_dict(get_confirmation(user, copy_id))
        if source["status"] != "approved":
            fail("Only approved confirmations can be used to transfer an employee.", 409)
        if source["employer_id"] != context["employer_id"]:
            fail("Employer changes require a separate onboarding", 409)
        same = source["client_id"] == context["client_id"] and source["end_client_id"] == context["end_client_id"]
        values = _values(source, FIELD_NAMES if same else PERSONAL_FIELDS)
        for name in ("date_of_issue", "start_date", "end_date"):
            values[name] = None
        values["doc_id_copy"] = "yes"
        employee_id = source["employee_id"]
        result["copy"] = {"id": source["id"], "reference_code": source["reference_code"], "same_assignment": same}
    elif employee_id:
        employee = db.session.get(Employee, employee_id)
        if employee is None or not employee_allowed(user, employee_id) or employee.employer_id != context["employer_id"]:
            fail("Employee is outside your permitted scope", 403)
        values.update(first_name=employee.first_name, last_name=employee.last_name)
    context_payload = _context_payload(context)
    if not values.get("end_client_kvk"):
        values["end_client_kvk"] = context_payload["master_kvk"]
    if not values.get("end_client_btw"):
        values["end_client_btw"] = context_payload["master_btw"]
    result.update(record=None, context=context_payload, values=values, corrections=[], reason_mode="per_field",
                  general_reason="", attachments=[], employee_id=employee_id)
    return ok(result)


# --------------------------------------------------------------------------- validation
def clean_fields(data):
    result = {}
    for spec in EDITABLE_FIELDS:
        key = spec["name"]
        if key not in data:
            continue
        raw = data[key]
        if isinstance(raw, (dict, list, tuple)):
            _field_fail("Invalid value for " + spec["label"], key)
        value = str(raw if raw is not None else "").strip()
        if not value:
            result[key] = None
            continue
        kind = spec["type"]
        if len(value.encode("utf-8")) > (20000 if kind == "textarea" else 255):
            _field_fail("Value is too long: " + spec["label"], key)
        if kind in CHOICES and value not in CHOICES[kind]:
            _field_fail("Invalid selection: " + spec["label"], key)
        if kind == "number":
            try:
                number = Decimal(value.replace(",", "."))
            except InvalidOperation:
                _field_fail("Invalid number: " + spec["label"], key)
            if not number.is_finite() or number < 0:
                _field_fail("Invalid number: " + spec["label"], key)
            result[key] = number
            continue
        if kind == "date":
            try:
                if not re.fullmatch(r"\d{4}-\d{2}-\d{2}", value):
                    raise ValueError
                result[key] = date.fromisoformat(value)
            except ValueError:
                _field_fail("Invalid date: " + spec["label"], key)
            continue
        if kind == "time":
            if not re.fullmatch(r"(?:[01]\d|2[0-3]):[0-5]\d(?::[0-5]\d)?", value):
                _field_fail("Invalid time: " + spec["label"], key)
            result[key] = time.fromisoformat(value)
            continue
        if kind == "email" and not EMAIL_PATTERN.fullmatch(value):
            _field_fail("Invalid email address: " + spec["label"], key)
        result[key] = value
    return result


def canonical_profession(value):
    return db.session.scalar(select(Profession.english_name).where(Profession.english_name == value).limit(1))


def canonical_cla(value):
    return db.session.scalar(select(Cla.name).where(Cla.name == value).limit(1))


def validate_cla_salary(cla_name, gross_pay, net_pay):
    if not cla_name:
        return
    cla = db.session.scalar(select(Cla).where(Cla.name == cla_name).limit(1))
    if cla is None:
        _field_fail("Select a CLA from Settings / CLA", "cla")
    for key, pay, field in (("gross", gross_pay, "gross_hourly_salary"), ("net", net_pay, "net_hourly_salary")):
        if pay is None or str(pay).strip() == "":
            continue
        try:
            amount = Decimal(str(pay).replace(",", "."))
        except InvalidOperation:
            _field_fail(f"Invalid actual {key} pay per hour", field)
        if not amount.is_finite() or amount < 0:
            _field_fail(f"Invalid actual {key} pay per hour", field)
        lower, upper = getattr(cla, f"{key}_min"), getattr(cla, f"{key}_max")
        if (lower is not None and amount < lower) or (upper is not None and amount > upper):
            limit = lambda value: f"{value:.2f}" if value is not None else "unlimited"
            _field_fail(f"Actual {key} pay per hour does not match the selected CLA salary range "
                        f"({limit(lower)} – {limit(upper)} €/hour).", field)


def validate_assignment_dates(record):
    today = date.today()

    def as_date(value):
        if value in (None, ""):
            return None
        return value if isinstance(value, date) else date.fromisoformat(str(value)[:10])

    start, end, issued = (as_date(record.get(key)) for key in ("start_date", "end_date", "date_of_issue"))
    if start and start < today:
        _field_fail("Assignment start date cannot be earlier than today.", "start_date")
    if issued and issued < today:
        _field_fail("Date of issue cannot be earlier than today.", "date_of_issue")
    if end and end < (start or today):
        _field_fail("Assignment end date cannot be earlier than the assignment start date.", "end_date")


def _same(old, new):
    if old is None or new is None:
        return old is None and new is None
    if isinstance(old, Decimal) or isinstance(new, Decimal):
        try:
            return Decimal(str(old)) == Decimal(str(new))
        except InvalidOperation:
            return False
    return str(old) == str(new)


# --------------------------------------------------------------------------- save
def save(user):
    require_preparer(user)
    data = body()
    record_id = optional_int(data.get("id"), "confirmation")
    source_id = optional_int(data.get("copy_from"), "confirmation")
    require(user, "confirmations", "edit" if record_id else "create")
    submitted = clean_fields(data)
    if submitted.get("nl_registered") == "yes":
        _field_fail(RESIDENT_MESSAGE, "nl_registered")
    for key, finder, message in (("position", canonical_profession, "Select an Exact job title from Settings / Professions"),
                                 ("cla", canonical_cla, "Select a CLA from Settings / CLA")):
        if submitted.get(key):
            found = finder(submitted[key])
            if not found:
                _field_fail(message, key)
            submitted[key] = found
    submitted["doc_id_copy"] = "yes"

    base = get_confirmation(user, record_id, lock=True) if record_id else None
    if base is not None:
        if base.status not in EDITABLE:
            fail("Only drafts and returned records may be edited", 409)
        context = {"employer_id": base.employer_id, "agency_id": base.agency_id, "client_id": base.client_id,
                   "end_client_id": base.end_client_id}
        employee_id = base.employee_id
    else:
        context = assignment_context(user, data.get("end_client_id"))
        employee_id = optional_int(data.get("employee_id"), "employee")
        if source_id:
            source = confirmation_dict(get_confirmation(user, source_id))
            if source["status"] != "approved":
                fail("Only approved confirmations can be copied", 409)
            if source["employer_id"] != context["employer_id"]:
                fail("Employer changes require a separate onboarding", 409)
            same = source["client_id"] == context["client_id"] and source["end_client_id"] == context["end_client_id"]
            carry = {name: source[name] for name in FIELD_NAMES
                     if (same or name in PERSONAL_FIELDS) and not _fixed(name)}
            issue_date = submitted.get("date_of_issue")
            submitted = {**carry, **submitted, "doc_id_copy": "yes", "date_of_issue": issue_date}
            employee_id = source["employee_id"]
        elif employee_id:
            if not employee_allowed(user, employee_id):
                fail("Employee is outside your permitted scope", 403)
        if employee_id:
            employee = db.session.get(Employee, employee_id)
            if employee is None or employee.employer_id != context["employer_id"]:
                fail("Employee does not belong to this employer", 403)

    merged = {**(base.as_dict() if base is not None else {}), **submitted}
    validate_cla_salary(merged.get("cla"), merged.get("gross_hourly_salary"), merged.get("net_hourly_salary"))
    validate_assignment_dates(merged)

    if base is None:
        if not employee_id:
            employee = Employee(employee_code=f"LC-{date.today():%y%m%d}-{secrets.token_hex(4).upper()}",
                                employer_id=context["employer_id"],
                                first_name=submitted.get("first_name") or "Incomplete",
                                last_name=submitted.get("last_name") or "Draft")
            db.session.add(employee)
            db.session.flush()
            employee_id = employee.id
        record = Confirmation(**context, **submitted, employee_id=employee_id, previous_id=source_id,
                              created_by=user.id, status="draft")
        db.session.add(record)
        db.session.flush()
        record.reference_code = f"CF-{date.today():%Y}-{record.id:06d}"
        audit(record.id, user.id, "copied" if source_id else "created", {"source_id": source_id})
    else:
        record = base
        changes = [key for key, value in submitted.items() if not _same(getattr(record, key), value)]
        for key in changes:
            setattr(record, key, submitted[key])
        if changes:
            audit(record.id, user.id, "draft_updated", {"changed_fields": changes})
    db.session.commit()
    return ok({"confirmation": {"id": record.id, "reference_code": record.reference_code, "status": record.status}})


def _fixed(name):
    return any(item["name"] == name and item.get("fixed_text") for item in FIELDS)


# --------------------------------------------------------------------------- submit / delete
def submit(user, record_id):
    require_preparer(user)
    confirmation = get_confirmation(user, record_id, lock=True)
    if confirmation.status not in EDITABLE:
        fail("This confirmation cannot be submitted", 409)
    record = confirmation_dict(confirmation)
    if record.get("nl_registered") == "yes":
        _field_fail(RESIDENT_MESSAGE, "nl_registered")
    validate_assignment_dates(record)
    if record.get("position") and not canonical_profession(record["position"]):
        _field_fail("Exact job title is no longer in the Professions list. Select a valid profession before "
                    "submitting.", "position")
    if record.get("cla") and not canonical_cla(record["cla"]):
        _field_fail("CLA is no longer in the Settings / CLA list. Select a valid CLA before submitting.", "cla")
    validate_cla_salary(record.get("cla"), record.get("gross_hourly_salary"), record.get("net_hourly_salary"))
    try:
        validate_end_client_master(record)
    except AppError as error:
        raise FieldError(error.message, ["end_client_kvk", "end_client_btw"], error.status) from None
    missing = validate_submit(record)
    if missing:
        raise FieldError("Complete mandatory fields before submission: " + ", ".join(label(name) for name in missing),
                         missing)
    try:
        require_employee_id_attachment(record_id)
    except AppError as error:
        raise FieldError(error.message, ["employee_id_files"], error.status) from None
    confirmation.status = "pending"
    confirmation.submitted_at = func.now()
    db.session.execute(update(CorrectionRequest).where(CorrectionRequest.confirmation_id == record_id,
                                                       CorrectionRequest.resolved_at.is_(None))
                       .values(resolved_at=func.now()))
    audit(record_id, user.id, "submitted")
    db.session.commit()
    return ok({"confirmation": {"id": record_id, "reference_code": confirmation.reference_code, "status": "pending"}})


def delete_confirmation(user, record_id):
    require_preparer(user)
    record = get_confirmation(user, record_id, lock=True)
    if record.status not in EDITABLE:
        fail("Only drafts and returned confirmations can be deleted", 409)
    reference = record.reference_code
    db.session.execute(sql_delete(CorrectionRequest).where(CorrectionRequest.confirmation_id == record_id))
    db.session.execute(update(AuditLog).where(AuditLog.confirmation_id == record_id).values(confirmation_id=None))
    db.session.execute(sql_delete(ConfirmationAttachment).where(ConfirmationAttachment.confirmation_id == record_id))
    db.session.execute(sql_delete(Confirmation).where(Confirmation.id == record_id))
    audit(None, user.id, "confirmation_deleted", {"confirmation_id": record_id, "reference_code": reference})
    db.session.commit()
    shutil.rmtree(Path(current_app.config["STORAGE_PATH"]) / "attachments" / str(record_id), ignore_errors=True)
    return ok({"deleted": True})

# ====================================================================================================
# Attachments: upload / delete (agency or client, editable records) and download
# ====================================================================================================
EXTENSIONS = {".pdf", ".doc", ".docx", ".xls", ".xlsx", ".png", ".jpg", ".jpeg", ".txt"}
ID_EXTENSIONS = {".pdf", ".png", ".jpg", ".jpeg"}
MAX_FILE_SIZE = 10 * 1024 * 1024
MAX_FILE_COUNT = 10
MIME_TYPES = {
    ".pdf": "application/pdf",
    ".doc": "application/msword",
    ".docx": "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
    ".xls": "application/vnd.ms-excel",
    ".xlsx": "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
    ".png": "image/png",
    ".jpg": "image/jpeg",
    ".jpeg": "image/jpeg",
    ".txt": "text/plain; charset=utf-8",
}


def _attachment_dir(record_id):
    return Path(current_app.config["STORAGE_PATH"]) / "attachments" / str(record_id)


def _editable_record(user, record_id):
    record = get_confirmation(user, record_id, lock=True)
    if user.role not in PREPARING_ROLES or record.status not in EDITABLE:
        fail("Attachments can only be changed on editable confirmations", 403)
    return record


def _valid_content(extension, data):
    if extension == ".pdf":
        return data.startswith(b"%PDF-")
    if extension in (".doc", ".xls"):
        return data.startswith(bytes.fromhex("D0CF11E0A1B11AE1"))
    if extension in (".docx", ".xlsx"):
        try:
            with zipfile.ZipFile(io.BytesIO(data)) as archive:
                names = set(archive.namelist())
        except (zipfile.BadZipFile, ValueError):
            return False
        return ("word/document.xml" if extension == ".docx" else "xl/workbook.xml") in names
    if extension == ".png":
        return data.startswith(b"\x89PNG\r\n\x1a\n")
    if extension in (".jpg", ".jpeg"):
        return data.startswith(b"\xff\xd8\xff")
    if extension == ".txt":
        if b"\x00" in data:
            return False
        try:
            data.decode("utf-8-sig")
        except UnicodeDecodeError:
            return False
        return True
    return False


def upload_attachment(user, record_id):
    record = _editable_record(user, record_id)
    upload_file = request.files.get("file")
    if not upload_file or not upload_file.filename:
        fail("Choose a file to upload", 422)
    document_type = str(request.form.get("document_type") or "supporting").strip()
    if document_type not in ("employee_id", "supporting"):
        fail("Invalid document type", 422)
    name = Path(PureWindowsPath(upload_file.filename).name).name
    name = re.sub(r"[\x00-\x1f\x7f]", "", name).strip()[:180]
    extension = Path(name).suffix.lower()
    if not name or extension not in EXTENSIONS:
        fail(f"{name or 'File'}: allowed file types are PDF, Word, Excel, PNG, JPG, TXT", 422)
    if document_type == "employee_id" and extension not in ID_EXTENSIONS:
        fail(f"{name}: the employee ID must be a PDF, PNG or JPG file", 422)
    count = db.session.scalar(select(func.count(ConfirmationAttachment.id))
                              .where(ConfirmationAttachment.confirmation_id == record.id))
    if count >= MAX_FILE_COUNT:
        fail(f"{name}: maximum {MAX_FILE_COUNT} attachments per confirmation", 422)
    data = upload_file.stream.read(MAX_FILE_SIZE + 1)
    if not data or len(data) > MAX_FILE_SIZE:
        fail(f"{name}: the file must be non-empty and no larger than 10 MB", 422)
    if not _valid_content(extension, data):
        fail(f"{name}: the file format does not match its extension or is invalid", 422)

    directory = _attachment_dir(record.id)
    directory.mkdir(mode=0o700, parents=True, exist_ok=True)
    stored_name = uuid.uuid4().hex + extension
    target = directory / stored_name
    try:
        with target.open("xb") as output:
            output.write(data)
        target.chmod(0o600)
        attachment = ConfirmationAttachment(confirmation_id=record.id, filename=name, stored_name=stored_name,
                                            content_type=MIME_TYPES[extension], size_bytes=len(data),
                                            uploaded_by=user.id, document_type=document_type)
        db.session.add(attachment)
        db.session.flush()
        audit(record.id, user.id, "attachment_uploaded",
              {"filename": name, "attachment_id": attachment.id, "document_type": document_type})
        db.session.commit()
    except Exception:
        db.session.rollback()
        target.unlink(missing_ok=True)
        raise
    return ok({"attachment": {"id": attachment.id, "filename": attachment.filename,
                              "document_type": attachment.document_type, "size_bytes": attachment.size_bytes}}, 201)


def _attachment(attachment_id):
    attachment = db.session.get(ConfirmationAttachment, attachment_id)
    if attachment is None:
        fail("Attachment not found", 404)
    return attachment


def delete_attachment(user, attachment_id):
    attachment = _attachment(attachment_id)
    record = _editable_record(user, attachment.confirmation_id)
    stored_name, filename = attachment.stored_name, attachment.filename
    db.session.delete(attachment)
    audit(record.id, user.id, "attachment_deleted", {"filename": filename, "attachment_id": attachment_id})
    db.session.commit()
    (_attachment_dir(record.id) / stored_name).unlink(missing_ok=True)
    return ok({"deleted": True, "confirmation_id": record.id})


def download_attachment(user, attachment_id):
    attachment = _attachment(attachment_id)
    if user.role == "darbuotojas":
        fail("Attachment not found", 404)
    record = get_confirmation(user, attachment.confirmation_id)
    extension = Path(attachment.stored_name).suffix.lower()
    if extension not in EXTENSIONS or not re.fullmatch(r"[0-9a-f]{32}" + re.escape(extension), attachment.stored_name):
        fail("Attachment unavailable", 404)
    path = _attachment_dir(record.id) / attachment.stored_name
    if not path.is_file():
        fail("Attachment file is missing", 404)
    return send_file(path, as_attachment=True, download_name=attachment.filename,
                     mimetype=attachment.content_type, conditional=False)

# ====================================================================================================
# Documents: published HTML snapshot or PDF
# ====================================================================================================
def document(user, record_id):
    record = confirmation_dict(get_confirmation(user, record_id))
    return document_response(record, request.args.get("format", "html"), request.args.get("lang", "en"),
                             inline=request.args.get("inline") == "1")

# ====================================================================================================
# Employee folders: agencies › clients › employees › employee details
# ====================================================================================================
EMPLOYEE_PAGE_SIZE = 100
BROWSER_LEVELS = ("agencies", "clients", "employees", "details")
DIRECT_FOLDER = {"id": 0, "name": "Direct clients", "direct": True}


def _agency(user, value):
    agency_id = positive_int(value, "agency", allow_zero=True)
    scope = visible_clients_condition(user)
    if agency_id == 0:
        found = db.session.scalar(select(Client.id).where(Client.agency_id.is_(None), Client.is_active.is_(True),
                                                          scope).limit(1))
        if not found:
            fail("Agency not found or access denied", 404)
        return DIRECT_FOLDER
    agency = db.session.execute(select(Agency.id, Agency.name).where(
        Agency.id == agency_id, Agency.is_active.is_(True),
        exists().where(Client.agency_id == Agency.id, Client.is_active.is_(True), scope))).first()
    if agency is None:
        fail("Agency not found or access denied", 404)
    return {"id": agency.id, "name": agency.name}


def _client(user, agency, value):
    client_id = positive_int(value, "client")
    match = Client.agency_id.is_(None) if agency["id"] == 0 else Client.agency_id == agency["id"]
    client = db.session.scalar(select(Client).where(Client.id == client_id, match, Client.is_active.is_(True),
                                                    visible_clients_condition(user)))
    if client is None:
        fail("Client not found or access denied", 404)
    return client


def _employee(user, client, value):
    employee_id = positive_int(value, "employee")
    employee = db.session.scalar(select(Employee).where(
        Employee.id == employee_id, Employee.employer_id == client.employer_id,
        exists().where(Confirmation.employee_id == Employee.id, Confirmation.employer_id == Employee.employer_id,
                       Confirmation.client_id == client.id, confirmation_scope(user))))
    if employee is None:
        fail("Employee not found in this client", 404)
    return employee


def browse_employees(user):
    if user.role not in ("agentura", "klientas"):
        fail("Employee directory access denied", 403)
    level = request.args.get("level") or "agencies"
    if level not in BROWSER_LEVELS:
        fail("Invalid browser level", 422)
    scope = visible_clients_condition(user)

    if level == "agencies":
        rows = db.session.execute(select(Agency.id, Agency.name).where(
            Agency.is_active.is_(True),
            exists().where(Client.agency_id == Agency.id, Client.is_active.is_(True), scope))
            .order_by(Agency.name, Agency.id)).all()
        items = [{"id": row.id, "name": row.name} for row in rows]
        if db.session.scalar(select(Client.id).where(Client.agency_id.is_(None), Client.is_active.is_(True),
                                                     scope).limit(1)):
            items.append(DIRECT_FOLDER)
        return ok({"level": level, "items": items})

    agency = _agency(user, request.args.get("agency_id"))
    if level == "clients":
        match = Client.agency_id.is_(None) if agency["id"] == 0 else Client.agency_id == agency["id"]
        rows = db.session.execute(select(Client.id, Client.name).where(match, Client.is_active.is_(True), scope)
                                  .order_by(Client.name, Client.id)).all()
        return ok({"level": level, "agency": agency, "items": rows})

    client = _client(user, agency, request.args.get("client_id"))
    client_info = {"id": client.id, "name": client.name}
    if level == "employees":
        page = positive_int(request.args.get("page") or 0, "page", allow_zero=True)
        if page > 10000:
            fail("Invalid page", 422)
        rows = db.session.execute(
            select(Employee.id, Employee.employee_code, Employee.first_name, Employee.last_name,
                   func.max(Confirmation.updated_at).label("last_updated"))
            .join(Employee, (Employee.id == Confirmation.employee_id) & (Employee.employer_id == Confirmation.employer_id))
            .where(Confirmation.client_id == client.id, Confirmation.employer_id == client.employer_id,
                   confirmation_scope(user))
            .group_by(Employee.id, Employee.employee_code, Employee.first_name, Employee.last_name)
            .order_by(Employee.last_name, Employee.first_name, Employee.id)
            .limit(EMPLOYEE_PAGE_SIZE + 1).offset(page * EMPLOYEE_PAGE_SIZE)).all()
        return ok({"level": level, "agency": agency, "client": client_info, "items": rows[:EMPLOYEE_PAGE_SIZE],
                   "has_more": len(rows) > EMPLOYEE_PAGE_SIZE, "page": page})

    employee = _employee(user, client, request.args.get("employee_id"))
    in_scope = (Confirmation.employee_id == employee.id, Confirmation.employer_id == employee.employer_id,
                confirmation_scope(user))
    records = db.session.execute(
        select(Confirmation.id, Confirmation.reference_code, Confirmation.status, Confirmation.position,
               Confirmation.start_date, Confirmation.end_date, Confirmation.updated_at, Confirmation.approved_at,
               Confirmation.email, Confirmation.phone, Confirmation.client_id, Client.name.label("client_name"),
               EndClient.name.label("end_client_name"), AssignmentHistory.is_current,
               AssignmentHistory.start_date.label("history_start_date"),
               AssignmentHistory.end_date.label("history_end_date"))
        .join(Client, Client.id == Confirmation.client_id)
        .join(EndClient, EndClient.id == Confirmation.end_client_id)
        .outerjoin(AssignmentHistory, AssignmentHistory.confirmation_id == Confirmation.id)
        .where(*in_scope)
        .order_by((Confirmation.client_id == client.id).desc(), Confirmation.updated_at.desc(),
                  Confirmation.id.desc())).all()
    attachments = db.session.execute(
        select(ConfirmationAttachment.id, ConfirmationAttachment.confirmation_id, ConfirmationAttachment.filename,
               ConfirmationAttachment.document_type, ConfirmationAttachment.size_bytes,
               ConfirmationAttachment.created_at, Confirmation.reference_code, Confirmation.client_id,
               Client.name.label("client_name"))
        .join(Confirmation, Confirmation.id == ConfirmationAttachment.confirmation_id)
        .join(Client, Client.id == Confirmation.client_id)
        .where(*in_scope)
        .order_by((Confirmation.client_id == client.id).desc(), ConfirmationAttachment.created_at.desc(),
                  ConfirmationAttachment.id.desc())).all()
    return ok({"level": level, "agency": agency, "client": client_info,
               "employee": {"id": employee.id, "employee_code": employee.employee_code,
                            "first_name": employee.first_name, "last_name": employee.last_name},
               "records": records, "attachments": attachments})
