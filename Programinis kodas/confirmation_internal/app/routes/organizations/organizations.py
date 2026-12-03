from flask import Blueprint

from ...security import internal_required, permission_required
from . import organizations_functions

bp = Blueprint("organizations", __name__)


@bp.get("/organizations")
@permission_required("organizations")
@internal_required
def organizations():
    return organizations_functions.organizations_page()


@bp.post("/organizations")
@permission_required("organizations", "create")
@internal_required
def create():
    return organizations_functions.create_submit()


@bp.get("/organizations/<kind>/<int:org_id>/edit")
@permission_required("organizations", "edit")
@internal_required
def edit(kind, org_id):
    return organizations_functions.edit_page(kind, org_id)


@bp.post("/organizations/<kind>/<int:org_id>/edit")
@permission_required("organizations", "edit")
@internal_required
def edit_submit(kind, org_id):
    return organizations_functions.update_submit(kind, org_id)
