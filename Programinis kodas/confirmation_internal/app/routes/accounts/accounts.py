from flask import Blueprint

from ...security import internal_required, permission_required
from . import accounts_functions

bp = Blueprint("accounts", __name__)


@bp.get("/accounts")
@permission_required("accounts")
@internal_required
def accounts():
    return accounts_functions.accounts_page()


@bp.post("/accounts")
@permission_required("accounts", "create")
@internal_required
def create():
    return accounts_functions.create_account_submit()


@bp.get("/accounts/<int:account_id>/edit")
@permission_required("accounts", "edit")
@internal_required
def edit(account_id):
    return accounts_functions.edit_page(account_id)


@bp.post("/accounts/<int:account_id>/edit")
@permission_required("accounts", "edit")
@internal_required
def edit_submit(account_id):
    return accounts_functions.update_account_submit(account_id)


@bp.post("/accounts/<int:account_id>/email")
@permission_required("accounts", "edit")
@internal_required
def change_email(account_id):
    return accounts_functions.change_email_submit(account_id)


@bp.post("/accounts/<int:account_id>/password-reset")
@permission_required("accounts", "edit")
@internal_required
def reset_password(account_id):
    return accounts_functions.reset_password_submit(account_id)


@bp.post("/accounts/<int:account_id>/lock")
@permission_required("accounts", "edit")
@internal_required
def lock(account_id):
    return accounts_functions.lock_submit(account_id)
