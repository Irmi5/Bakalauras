from flask import Blueprint

from ...security import permission_required
from . import dashboard_functions

bp = Blueprint("dashboard", __name__)


@bp.get("/dashboard")
@permission_required("dashboard")
def dashboard():
    return dashboard_functions.dashboard_page()
