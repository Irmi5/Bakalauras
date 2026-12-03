from flask import Blueprint

from ...security import internal_required, permission_required
from . import settings_functions

bp = Blueprint("settings", __name__)


@bp.get("/settings")
@permission_required("settings")
@internal_required
def settings():
    return settings_functions.settings_page()


@bp.post("/settings/professions")
@permission_required("settings", "create")
@internal_required
def profession_create():
    return settings_functions.profession_create_submit()


@bp.get("/settings/professions/<int:profession_id>")
@permission_required("settings")
@internal_required
def profession_edit(profession_id):
    return settings_functions.profession_edit_page(profession_id)


@bp.post("/settings/professions/<int:profession_id>")
@permission_required("settings", "edit")
@internal_required
def profession_update(profession_id):
    return settings_functions.profession_update_submit(profession_id)


@bp.post("/settings/professions/<int:profession_id>/delete")
@permission_required("settings", "delete")
@internal_required
def profession_delete(profession_id):
    return settings_functions.profession_delete_submit(profession_id)


@bp.post("/settings/cla")
@permission_required("settings", "create")
@internal_required
def cla_create():
    return settings_functions.cla_create_submit()


@bp.get("/settings/cla/<int:cla_id>")
@permission_required("settings")
@internal_required
def cla_edit(cla_id):
    return settings_functions.cla_edit_page(cla_id)


@bp.post("/settings/cla/<int:cla_id>")
@permission_required("settings", "edit")
@internal_required
def cla_update(cla_id):
    return settings_functions.cla_update_submit(cla_id)


@bp.post("/settings/cla/<int:cla_id>/delete")
@permission_required("settings", "delete")
@internal_required
def cla_delete(cla_id):
    return settings_functions.cla_delete_submit(cla_id)
