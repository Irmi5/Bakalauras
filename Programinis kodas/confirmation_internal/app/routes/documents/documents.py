from flask import Blueprint

from ...security import permission_required
from . import documents_functions

bp = Blueprint("documents", __name__)


@bp.get("/confirmations/<int:record_id>/document")
@permission_required("confirmations")
def page(record_id):
    return documents_functions.document_page(record_id)


@bp.get("/confirmations/<int:record_id>/document/file")
@permission_required("confirmations")
def file(record_id):
    return documents_functions.document_file(record_id)
