from flask import Blueprint

from ...security import internal_required, permission_required
from . import employees_functions

bp = Blueprint("employees", __name__)


@bp.get("/employees")
@permission_required("employees")
@internal_required
def employees():
    return employees_functions.browser_page()


@bp.get("/employees/file/<int:attachment_id>")
@permission_required("employees")
@internal_required
def employee_file(attachment_id):
    return employees_functions.employee_file(attachment_id)


@bp.get("/employees/document/<int:record_id>")
@permission_required("employees")
@internal_required
def employee_document(record_id):
    return employees_functions.employee_document(record_id)
