from flask import Blueprint

from . import external_api_functions
from .external_api_functions import PREFIX, acting_user, json_errors, service_only

bp = json_errors(Blueprint("external_api", __name__, url_prefix=PREFIX))


# --------------------------------------------------------------------------- sign-in and passwords
@bp.post("/auth/login")
@service_only
def login():
    return external_api_functions.login()


@bp.get("/auth/me")
@acting_user(allow_password_change=True)
def me(user):
    return external_api_functions.me(user)


@bp.post("/auth/change-password")
@acting_user(allow_password_change=True)
def change_password(user):
    return external_api_functions.change_password(user)


@bp.post("/auth/forgot-password")
@service_only
def forgot_password():
    return external_api_functions.forgot_password()


@bp.post("/auth/reset-password")
@service_only
def reset_password():
    return external_api_functions.reset_password()


# --------------------------------------------------------------------------- overview
@bp.get("/dashboard")
@acting_user("dashboard")
def dashboard(user):
    return external_api_functions.dashboard(user)


@bp.get("/history")
@acting_user("employees")
def history(user):
    return external_api_functions.history(user)


# --------------------------------------------------------------------------- confirmations
@bp.get("/confirmations")
@acting_user("confirmations")
def confirmations(user):
    return external_api_functions.confirmations(user)


@bp.get("/confirmations/choices")
@acting_user("confirmations", "create")
def choices(user):
    return external_api_functions.choices(user)


@bp.get("/confirmations/form")
@acting_user("confirmations")
def form(user):
    return external_api_functions.form(user)


@bp.post("/confirmations/save")
@acting_user("confirmations")
def save(user):
    return external_api_functions.save(user)


@bp.get("/confirmations/<int:record_id>")
@acting_user("confirmations")
def detail(user, record_id):
    return external_api_functions.detail(user, record_id)


@bp.post("/confirmations/<int:record_id>/submit")
@acting_user("confirmations", "edit")
def submit(user, record_id):
    return external_api_functions.submit(user, record_id)


@bp.post("/confirmations/<int:record_id>/delete")
@acting_user("confirmations", "edit")
def delete_confirmation(user, record_id):
    return external_api_functions.delete_confirmation(user, record_id)


@bp.get("/confirmations/<int:record_id>/document")
@acting_user("confirmations")
def document(user, record_id):
    return external_api_functions.document(user, record_id)


# --------------------------------------------------------------------------- attachments
@bp.post("/confirmations/<int:record_id>/attachments")
@acting_user("confirmations", "edit")
def upload_attachment(user, record_id):
    return external_api_functions.upload_attachment(user, record_id)


@bp.post("/attachments/<int:attachment_id>/delete")
@acting_user("confirmations", "delete")
def delete_attachment(user, attachment_id):
    return external_api_functions.delete_attachment(user, attachment_id)


@bp.get("/attachments/<int:attachment_id>/download")
@acting_user("confirmations")
def download_attachment(user, attachment_id):
    return external_api_functions.download_attachment(user, attachment_id)


# --------------------------------------------------------------------------- employee folders
@bp.get("/employees")
@acting_user("employees")
def employees(user):
    return external_api_functions.browse_employees(user)
