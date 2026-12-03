from flask import Blueprint

from ...security import permission_required
from . import confirmations_functions

bp = Blueprint("confirmations", __name__)


@bp.get("/confirmations")
@permission_required("confirmations")
def confirmations():
    return confirmations_functions.list_page()


@bp.get("/confirmations/<int:record_id>")
@permission_required("confirmations")
def view(record_id):
    return confirmations_functions.detail_page(record_id)


@bp.post("/confirmations/<int:record_id>/send-to-sign")
@permission_required("confirmations", "edit")
def send_to_sign(record_id):
    return confirmations_functions.send_to_sign(record_id)


@bp.get("/confirmations/<int:record_id>/review")
@permission_required("confirmations", "edit")
def review(record_id):
    return confirmations_functions.review_page(record_id)


@bp.post("/confirmations/<int:record_id>/review")
@permission_required("confirmations", "edit")
def review_submit(record_id):
    return confirmations_functions.review_submit(record_id)
