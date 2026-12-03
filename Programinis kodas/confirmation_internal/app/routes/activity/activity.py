from flask import Blueprint

from ...security import internal_required, permission_required
from . import activity_functions

bp = Blueprint("activity", __name__)


@bp.get("/activity")
@permission_required("activity")
@internal_required
def activity():
    return activity_functions.activity_page()
