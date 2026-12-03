import hashlib
import re
import secrets
from datetime import timedelta
from uuid import uuid4

from flask import current_app, flash, redirect, render_template, request, url_for
from flask_login import current_user
from sqlalchemy import func, select, update

from ...audit import audit, audit_section, metadata_dict
from ...documents import documents_dir, has_pdf, pdf_from_html, render_document
from ...errors import fail
from ...extensions import db
from ...fields import FIELDS, REQUIRED, grouped_values, label, validate_submit
from ...models import (AssignmentHistory, AuditLog, Client, Confirmation, ConfirmationAttachment, CorrectionRequest,
                       Document, Employee, EndClient, IntegrationOutbox, User)
from ...pdf_template import create_confirmation_pdf, is_retiva
from ...scope import confirmation_dict, confirmation_scope, get_confirmation
from ...security import (default_section_permissions, has_permission, hash_password, require_permission,
                         save_section_permissions)
from ...web import STATUS_LABELS, form_result

EMAIL_PATTERN = re.compile(r"[^\s@]+@[^\s@]+\.[^\s@]+")
REASON_MODES = ("none", "general", "per_field")


# --------------------------------------------------------------------------- list
def list_confirmations(user, limit=300, search="", status=""):
    query = (select(Confirmation.id, Confirmation.reference_code, Confirmation.previous_id, Confirmation.first_name,
                    Confirmation.last_name, Confirmation.status, Confirmation.updated_at, Confirmation.created_at,
                    Client.name.label("client_name"), EndClient.name.label("end_client_name"))
             .join(Client, Client.id == Confirmation.client_id)
             .join(EndClient, EndClient.id == Confirmation.end_client_id)
             .where(confirmation_scope(user)))
    if status in STATUS_LABELS:
        query = query.where(Confirmation.status == status)
    if search:
        query = query.where(Confirmation.reference_code.contains(search, autoescape=True)
                            | Confirmation.first_name.contains(search, autoescape=True)
                            | Confirmation.last_name.contains(search, autoescape=True)
                            | func.concat_ws(" ", Confirmation.first_name, Confirmation.last_name).contains(search, autoescape=True)
                            | Client.name.contains(search, autoescape=True)
                            | EndClient.name.contains(search, autoescape=True))
    limit = min(500, max(1, int(limit)))
    return db.session.execute(query.order_by(Confirmation.updated_at.desc()).limit(limit)).all()


def list_page():
    search = (request.args.get("q") or "").strip()[:120]
    status = request.args.get("status") or ""
    rows = list_confirmations(current_user, search=search, status=status)
    return render_template("confirmations/list.html", rows=rows, search=search, status=status)


# --------------------------------------------------------------------------- detail
def _corrections(record_id):
    rows = db.session.execute(
        select(CorrectionRequest.field_name, CorrectionRequest.note, CorrectionRequest.created_at,
               ConfirmationAttachment.filename.label("attachment_filename"))
        .outerjoin(ConfirmationAttachment,
                   (ConfirmationAttachment.confirmation_id == CorrectionRequest.confirmation_id)
                   & (CorrectionRequest.field_name == func.concat("attachment:", ConfirmationAttachment.id)))
        .where(CorrectionRequest.confirmation_id == record_id, CorrectionRequest.resolved_at.is_(None))
        .order_by(CorrectionRequest.id)).all()
    return [dict(row._mapping) for row in rows]


def _correction_reason(record_id, corrections):
    mode, general = "per_field", ""
    if not corrections:
        return mode, general
    metadata = metadata_dict(db.session.scalar(
        select(AuditLog.meta).where(AuditLog.confirmation_id == record_id, AuditLog.action == "changes_requested")
        .order_by(AuditLog.id.desc()).limit(1)))
    if metadata.get("reason_mode") in REASON_MODES:
        mode = metadata["reason_mode"]
    names = metadata.get("attachments") or {}
    if isinstance(names, dict):
        for item in corrections:
            if item["field_name"].startswith("attachment:") and not item["attachment_filename"]:
                item["attachment_filename"] = str(names.get(item["field_name"]) or "")
    if mode == "general":
        general = str(metadata.get("reason") or "").strip()
        if not general:
            legacy = {str(item["note"]).strip() for item in corrections if item.get("note")}
            if len(legacy) == 1:
                general = legacy.pop()
    return mode, general


def _history(record_id):
    rows = db.session.execute(
        select(AuditLog.action, AuditLog.created_at, User.full_name.label("actor"))
        .outerjoin(User, User.id == AuditLog.actor_user_id)
        .where(AuditLog.confirmation_id == record_id).order_by(AuditLog.id.desc()).limit(100)).all()
    return [row for row in rows if has_permission(current_user, audit_section(row.action, record_id), "view")]


def _attachments(record_id, corrections=()):
    marked = {item["field_name"] for item in corrections}
    files = db.session.scalars(select(ConfirmationAttachment).where(ConfirmationAttachment.confirmation_id == record_id)
                               .order_by(ConfirmationAttachment.id)).all()
    return [{"file": item, "needs_correction": f"attachment:{item.id}" in marked} for item in files]


def detail_page(record_id, notice=None):
    record = confirmation_dict(get_confirmation(current_user, record_id))
    corrections = _corrections(record_id)
    reason_mode, general_reason = _correction_reason(record_id, corrections)
    marked = {item["field_name"] for item in corrections}
    context_items = [
        ("Reference", record["reference_code"], None),
        ("Agency", record["agency_name"] or "Direct", "agency_id"),
        ("Client", record["client_name"], "client_id"),
        ("End client", record["end_client_name"], "end_client_id"),
        ("End client KVK", record["end_client_kvk"], "end_client_kvk"),
        ("End client BTW", record["end_client_btw"], "end_client_btw"),
        ("Created", record["created_at"].strftime("%Y-%m-%d %H:%M") if record["created_at"] else None, None),
        ("Approved", record["approved_at"].strftime("%Y-%m-%d %H:%M") if record["approved_at"] else None, None),
    ]
    return render_template(
        "confirmations/view.html", record=record, context_items=context_items, groups=grouped_values(record),
        marked=marked, corrections=corrections, reason_mode=reason_mode, general_reason=general_reason,
        correction_label=label, attachments=_attachments(record_id, corrections), history=_history(record_id),
        has_pdf=has_pdf(record), notice=notice)


# --------------------------------------------------------------------------- send to sign
def initial_password():
    return current_app.config["INITIAL_PASSWORD"] or secrets.token_urlsafe(12)


def create_employee_account(user, record_id):
    require_permission(user, "accounts", "create")
    record = get_confirmation(user, record_id, lock=True)
    if record.status != "approved":
        fail("Only approved confirmations can be sent to sign", 409)
    existing = db.session.scalar(select(User).where(User.employee_id == record.employee_id).limit(1).with_for_update())
    if existing is not None:
        if existing.role != "darbuotojas":
            fail("This employee is linked to a different account role", 409)
        return existing, False, None
    email = str(record.email or "").strip().lower()
    if not EMAIL_PATTERN.fullmatch(email) or len(email) > 190:
        fail("An approved confirmation must contain a valid employee email", 422)
    if db.session.scalar(select(User.id).where(User.email == email).limit(1).with_for_update()):
        fail("This email is already registered to another account", 409)
    name = " ".join(str(value or "").strip() for value in (record.first_name, record.last_name)).strip()
    if not name or len(name) > 180:
        fail("An approved confirmation must contain a valid employee name", 422)
    password = initial_password()
    account = User(full_name=name, email=email, password_hash=hash_password(password), role="darbuotojas",
                   employee_id=record.employee_id, created_by=user.id, must_change_password=True)
    db.session.add(account)
    db.session.flush()
    save_section_permissions(account.id, default_section_permissions("darbuotojas"))
    audit(record_id, user.id, "employee_account_created", {"account_id": account.id, "employee_id": record.employee_id})
    db.session.commit()
    return account, True, None if current_app.config["INITIAL_PASSWORD"] else password


def send_to_sign(record_id):
    def run():
        account, created, password = create_employee_account(current_user, record_id)
        if not created:
            notice = f"Employee account already exists for {account.email}. No document was sent for signing."
        elif password:
            notice = (f"Employee account created for {account.email}. Temporary password: {password} — "
                      "give it to the employee securely; it must be changed at first sign-in.")
        else:
            notice = f"Employee account created for {account.email}. No document was sent for signing."
        return detail_page(record_id, notice=notice)
    return form_result(url_for("confirmations.view", record_id=record_id), run)


# --------------------------------------------------------------------------- review
def review_page(record_id):
    record = confirmation_dict(get_confirmation(current_user, record_id))
    if record["status"] != "pending":
        flash("Only pending confirmations can be reviewed.", "error")
        return redirect(url_for("confirmations.view", record_id=record_id))
    missing = {key for key in REQUIRED if str(record.get(key) or "").strip() == ""}
    entries = [{"name": "client_id", "label": "Client", "value": record["client_name"]},
               {"name": "end_client_id", "label": "End client", "value": record["end_client_name"]}]
    for item in FIELDS:
        if item.get("fixed_text"):
            continue
        raw = record.get(item["name"])
        if raw is None or str(raw).strip() == "":
            value = "—"
        elif item["type"] == "yesno":
            value = "Yes" if raw == "yes" else "No"
        else:
            value = str(raw)
        entries.append({"name": item["name"], "label": item["label"], "value": value})
    for entry in entries:
        entry["missing"] = entry["name"] in missing
    return render_template("confirmations/review.html", record=record, entries=entries,
                           attachments=_attachments(record_id), can_approve=current_user.role in ("admin", "personalas"))


def review_submit(record_id):
    decision = request.form.get("decision")
    back = url_for("confirmations.review", record_id=record_id)
    if decision == "changes":
        result = form_result(back, request_changes, current_user, record_id, request.form)
    elif decision == "approve":
        result = form_result(back, approve, current_user, record_id)
    else:
        fail("Invalid review decision", 400)
    return result


def request_changes(user, record_id, form):
    record = get_confirmation(user, record_id, lock=True)
    if record.status != "pending":
        fail("This record is not awaiting review", 409)
    files = db.session.scalars(select(ConfirmationAttachment).where(ConfirmationAttachment.confirmation_id == record_id)).all()
    file_names = {f"attachment:{item.id}": item.filename for item in files}
    allowed = {item["name"] for item in FIELDS} | {"employer_id", "client_id", "end_client_id"} | set(file_names)
    requested = form.getlist("fields")
    if any(name.startswith("attachment:") and name not in file_names for name in requested):
        fail("Invalid document selection", 422)
    selected = list(dict.fromkeys(name for name in requested if name in allowed))
    if not selected:
        fail("Select at least one field or document requiring correction.", 422)
    reason_mode = form.get("reason_mode") or "none"
    if reason_mode not in REASON_MODES:
        fail("Invalid correction reason type", 422)
    comment = (form.get("comment") or "").strip() if reason_mode == "general" else ""
    reasons = {name: (form.get("reason__" + name) or "").strip() for name in selected} if reason_mode == "per_field" else {}
    if len(comment) > 4000 or any(len(value) > 4000 for value in reasons.values()):
        fail("Correction reason is too long", 422)
    audit_data = {"fields": selected, "reason_mode": reason_mode}
    chosen_files = {name: file_names[name] for name in selected if name in file_names}
    if chosen_files:
        audit_data["attachments"] = chosen_files
    if comment:
        audit_data["reason"] = comment
    if reason_mode == "per_field":
        audit_data["field_reasons"] = {name: note for name, note in reasons.items() if note}

    db.session.execute(update(CorrectionRequest).where(CorrectionRequest.confirmation_id == record_id,
                                                       CorrectionRequest.resolved_at.is_(None))
                       .values(resolved_at=func.now()))
    for name in selected:
        db.session.add(CorrectionRequest(confirmation_id=record_id, field_name=name, reviewer_id=user.id,
                                         note=reasons.get(name) or None))
    record.status = "changes_required"
    audit(record_id, user.id, "changes_requested", audit_data)
    db.session.commit()
    flash("Corrections requested. The confirmation was returned to the agency or client.")
    return redirect(url_for("confirmations.view", record_id=record_id))


def validate_end_client_master(record):
    end_client = db.session.get(EndClient, record["end_client_id"])
    if end_client is None or not str(end_client.name or "").strip():
        fail("The end client must have a legal name.", 422)
    if not all(str(record.get(key) or "").strip() for key in ("end_client_kvk", "end_client_btw")):
        fail("Enter the end client KVK and BTW numbers before submission.", 422)


def require_employee_id_attachment(record_id):
    if not db.session.scalar(select(ConfirmationAttachment.id).where(
            ConfirmationAttachment.confirmation_id == record_id,
            ConfirmationAttachment.document_type == "employee_id").limit(1)):
        fail("Attach the employee ID document before submitting for review.", 422)


def approve(user, record_id):
    if user.role not in ("admin", "personalas"):
        fail("Only Personnel can approve a confirmation", 403)
    confirmation = get_confirmation(user, record_id, lock=True)
    if confirmation.status != "pending":
        fail("This record is not awaiting review", 409)
    record = confirmation_dict(confirmation)
    missing = validate_submit(record)
    validate_end_client_master(record)
    if missing:
        fail("Mandatory fields missing: " + ", ".join(missing), 422)
    require_employee_id_attachment(record_id)

    directory = documents_dir()
    directory.mkdir(mode=0o700, parents=True, exist_ok=True)
    stem = f"{record['reference_code']}-v1-{uuid4().hex[:12]}"
    written = []
    try:
        html = render_document(record)
        html_path = directory / f"{stem}.html"
        html_path.write_text(html, encoding="utf-8")
        written.append(html_path)
        pdf = create_confirmation_pdf(record) if is_retiva(record) else pdf_from_html(html)
        pdf_path = None
        if pdf:
            pdf_path = directory / f"{stem}.pdf"
            pdf_path.write_bytes(pdf)
            written.append(pdf_path)

        confirmation.status = "approved"
        confirmation.approved_at = func.now()
        confirmation.approved_by = user.id
        employee = db.session.get(Employee, confirmation.employee_id)
        employee.first_name = confirmation.first_name
        employee.last_name = confirmation.last_name

        start = confirmation.start_date
        current_rows = db.session.scalars(select(AssignmentHistory).where(
            AssignmentHistory.employee_id == confirmation.employee_id,
            AssignmentHistory.is_current.is_(True)).with_for_update()).all()
        for previous in current_rows:
            previous.is_current = False
            if start and (previous.start_date is None or previous.start_date < start) \
                    and (previous.end_date is None or previous.end_date >= start):
                previous.end_date = start - timedelta(days=1)
            if previous.client_id != confirmation.client_id:
                db.session.execute(update(Confirmation).where(Confirmation.id == previous.confirmation_id,
                                                              Confirmation.status == "approved")
                                   .values(status="transferred"))
                audit(previous.confirmation_id, user.id, "transferred", {
                    "to_confirmation_id": record_id, "from_client_id": previous.client_id,
                    "to_client_id": confirmation.client_id})
        db.session.add(AssignmentHistory(employee_id=confirmation.employee_id, confirmation_id=record_id,
                                         client_id=confirmation.client_id, end_client_id=confirmation.end_client_id,
                                         start_date=confirmation.start_date, end_date=confirmation.end_date))
        db.session.add(Document(confirmation_id=record_id, document_type="html", protected_path=str(html_path),
                                sha256=hashlib.sha256(html_path.read_bytes()).hexdigest()))
        if pdf_path:
            db.session.add(Document(confirmation_id=record_id, document_type="pdf", protected_path=str(pdf_path),
                                    sha256=hashlib.sha256(pdf_path.read_bytes()).hexdigest()))
        for destination in ("headcount", "file_server"):
            db.session.add(IntegrationOutbox(confirmation_id=record_id, destination=destination, state="pending"))
        audit(record_id, user.id, "approved", {"pdf_generated": bool(pdf_path), "headcount_status": "pending",
                                               "file_server_status": "pending"})
        db.session.commit()
    except Exception:
        db.session.rollback()
        for path in written:
            path.unlink(missing_ok=True)
        raise
    flash("Confirmation approved and added to the employee history.")
    return redirect(url_for("confirmations.view", record_id=record_id))
