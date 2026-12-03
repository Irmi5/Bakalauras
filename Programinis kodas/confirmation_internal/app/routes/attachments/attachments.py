from flask import Blueprint

from ...security import permission_required
from . import attachments_functions

bp = Blueprint("attachments", __name__)


@bp.get("/attachments/<int:attachment_id>/download")
@permission_required("confirmations")
def download(attachment_id):
    return attachments_functions.download(attachment_id)
